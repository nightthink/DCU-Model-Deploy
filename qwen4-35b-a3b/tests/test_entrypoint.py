"""从独立解包的正式入口验证状态与资源归属，所有设备／Docker调用均为PATH替身。"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest


MODEL = Path(__file__).resolve().parents[1]


class EntrypointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="qwen4-entry-", dir="/tmp/opencode")
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.base = Path(cls.temporary.name)
        result = subprocess.run(["bash", str(MODEL / "build_package.sh"), "all", str(cls.base / "out")],
                                capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr)
        for archive in (cls.base / "out").glob("*.tar.gz"):
            with tarfile.open(archive) as bundle:
                bundle.extractall(cls.base / "templates", filter="data")

    def setUp(self):
        self.temporary_case = tempfile.TemporaryDirectory(prefix="case-", dir=self.base)
        self.addCleanup(self.temporary_case.cleanup)
        self.work = Path(self.temporary_case.name)
        self.binary = self.work / "bin"
        self.binary.mkdir()
        self.db = self.work / "docker.json"
        self.environment = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PATH": str(self.binary) + os.pathsep + os.environ["PATH"],
                            "Q4_TEST_DOCKER_STATE": str(self.db), "MODEL_TIMEOUT": "10", "START_TIMEOUT": "10",
                            "COMMAND_TIMEOUT": "5", "REQUEST_TIMEOUT": "2", "STOP_TIMEOUT": "2", "PREPARE_TIMEOUT": "5"}
        for key in ("LC_STATE_DIR", "LC_UP_SH", "LAUNCH_ID", "LAUNCH_CALLBACK", "MODEL_DIR", "GPUS", "HOST", "PORT", "IMAGE"):
            self.environment.pop(key, None)
        self.install("docker", f'#!/bin/bash\nexec flock -x "$Q4_TEST_DOCKER_STATE.lock" {sys.executable} {Path(__file__).with_name("fake_docker.py")} "$@"\n')
        self.install("python3", f'''#!{sys.executable}
import json,os,sys
if len(sys.argv)>2 and sys.argv[1]=='-B' and sys.argv[2].endswith('/runtime.py') and len(sys.argv)>3 and sys.argv[3] in ('gpu-free','gpu-sysfs'):
 data=json.load(open(os.environ['Q4_TEST_DOCKER_STATE']))
 if data.get('gpu_busy'): print('测试：他人GPU句柄占用'); sys.exit(1)
 sys.exit(0)
os.execv({sys.executable!r}, [{sys.executable!r},*sys.argv[1:]])
''')
        self.install("ss", f'''#!{sys.executable}
import json,os
data=json.load(open(os.environ['Q4_TEST_DOCKER_STATE']))
if data.get('port_busy'): print('LISTEN 0 128 0.0.0.0:18000 0.0.0.0:*')
''')
        self.install("ls", f'''#!{sys.executable}
import json,os,sys
if '/sys/class/kfd/kfd/proc/' in sys.argv or '/sys/class/kfd/kfd/proc' in sys.argv:
 data=json.load(open(os.environ['Q4_TEST_DOCKER_STATE']))
 if data.get('resources_stuck') or any(row['State']['Running'] for row in data['containers'].values()): print('8800')
 sys.exit(0)
os.execv({shutil.which('ls')!r}, ['ls',*sys.argv[1:]])
''')
        self.select_line("21")

    def install(self, name, source):
        target = self.binary / name
        target.write_text(source)
        target.chmod(0o755)

    def select_line(self, line):
        self.root = self.work / ("q4-kit-" + line)
        shutil.copytree(self.base / "templates" / self.root.name, self.root)
        self.manifest = json.loads((self.root / "MANIFEST.json").read_text())
        self.db.write_text(json.dumps({"manifest": self.manifest, "containers": {}, "operations": [], "counter": 0, "ready": True}))
        self.model = self.work / ("model-" + line)
        self.model.mkdir()
        rows = []
        # 小文件是假模型，只验证核验流程；不把其通过当作真实固定权重的验收。
        original = json.loads((self.root / "model-manifest.json").read_text())
        for item in original["files"]:
            data = json.dumps({"fixture": item["path"]}).encode()
            (self.model / item["path"]).write_bytes(data)
            rows.append({"path": item["path"], "size": len(data), "hash_kind": "sha256", "digest": hashlib.sha256(data).hexdigest()})
        (self.root / "model-manifest.json").write_text(json.dumps({**original, "files": rows}))
        self.rehash()

    def rehash(self):
        for row in self.manifest["files"]:
            row["sha256"] = hashlib.sha256((self.root / row["path"]).read_bytes()).hexdigest()
        (self.root / "MANIFEST.json").write_text(json.dumps(self.manifest))

    def call(self, *args, environment=None):
        return subprocess.run(["bash", str(self.root / "up.sh"), *args], cwd=self.work,
                              env={**self.environment, **(environment or {})}, capture_output=True, text=True, timeout=25)

    def start(self, *args):
        return self.call("start", "MODEL_DIR=" + str(self.model), "GPUS=0,1,2,3", "PORT=18000", *args)

    def wait(self, code=0):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            result = self.call("state", "PORT=18000")
            if result.returncode != 20:
                self.assertEqual(result.returncode, code, result.stdout + result.stderr + self.worker_logs())
                return result
            time.sleep(0.05)
        self.fail("测试Worker未在限时内结束：" + self.worker_logs())

    def worker_logs(self):
        return "\n".join(path.read_text() for path in (self.root / "logs").glob("worker-*.log")) if (self.root / "logs").exists() else ""

    def database(self, **changes):
        data = json.loads(self.db.read_text())
        if changes:
            data.update(changes)
            self.db.write_text(json.dumps(data))
        return data

    def test_default_dispatch_ready_readonly_state_and_logs(self):
        result = self.call(environment={"MODEL_DIR": str(self.model), "GPUS": "0,1,2,3", "PORT": "18000"})
        self.assertEqual(result.returncode, 20, result.stdout + result.stderr)
        self.wait()
        snapshot = json.loads((self.root / "state/snapshot-18000.json").read_text())
        self.assertEqual(snapshot["state"], "READY")
        events = [json.loads(line) for line in (self.root / ("state/events-" + snapshot["launch_id"] + ".jsonl")).read_text().splitlines()]
        self.assertEqual([row["state"] for row in events], ["STARTING", "READY"])
        before = {str(path): path.stat().st_mtime_ns for path in self.root.rglob("*")}
        self.assertEqual(self.call("status", "PORT=18000").returncode, 0)
        self.assertEqual(before, {str(path): path.stat().st_mtime_ns for path in self.root.rglob("*")})
        self.assertEqual(self.call("logs", "PORT=18000").returncode, 0)
        record = next(iter(self.database()["containers"].values()))
        self.assertEqual(record["HostConfig"]["NetworkMode"], "host")
        self.assertFalse(record["HostConfig"]["PortBindings"])
        self.assertTrue(record["HostConfig"]["ReadonlyRootfs"])
        self.assertIn("/kit/container.sh", record["Config"]["Cmd"])
        self.assertIn("HOST=0.0.0.0", record["Config"]["Env"])
        self.assertEqual(self.call("stop", "PORT=18000").returncode, 51)

    def test_restart_preserves_actual_configuration_not_current_environment(self):
        self.assertEqual(self.start("HOST=192.0.2.10", "CPUS=3", "MEMORY=64g", "PIDS=333").returncode, 20)
        self.wait()
        old = next(iter(self.database()["containers"].values()))
        result = self.call("restart", "PORT=18000", environment={"HOST": "127.0.0.1", "CPUS": "1", "MODEL_DIR": "/wrong", "GPUS": "7,8,9,10"})
        self.assertEqual(result.returncode, 20, result.stdout + result.stderr)
        self.wait()
        new = next(iter(self.database()["containers"].values()))
        self.assertNotEqual(old["Id"], new["Id"])
        self.assertNotEqual(old["Config"]["Labels"]["launch_id"], new["Config"]["Labels"]["launch_id"])
        for key in ("NanoCpus", "Memory", "PidsLimit", "ShmSize"):
            self.assertEqual(old["HostConfig"][key], new["HostConfig"][key])
        for value in ("HOST=192.0.2.10", "HIP_VISIBLE_DEVICES=0,1,2,3"):
            self.assertIn(value, new["Config"]["Env"])
        self.assertEqual(old["Mounts"], new["Mounts"])
        self.assertEqual(self.call("stop", "PORT=18000").returncode, 51)
        self.assertEqual(len(self.database()["containers"]), 1, "停止必须保留配置")
        self.assertEqual(self.call("restart", "PORT=18000").returncode, 20)
        self.wait()
        self.call("stop", "PORT=18000")

    def test_repeat_start_does_not_recreate_and_foreign_labels_block_mutation(self):
        self.assertEqual(self.start().returncode, 20)
        self.wait()
        before = self.database()
        self.assertEqual(self.start().returncode, 0)
        self.assertEqual(self.database()["counter"], before["counter"])
        self.assertNotEqual(self.start("HOST=127.0.0.1").returncode, 0)
        self.assertEqual(self.database()["counter"], before["counter"])
        record = next(iter(before["containers"].values()))
        record["Config"]["Labels"]["launch_id"] = "foreign"
        self.db.write_text(json.dumps(before))
        operations = len(before["operations"])
        self.assertNotEqual(self.call("stop", "PORT=18000").returncode, 51)
        self.assertNotEqual(self.call("restart", "PORT=18000").returncode, 20)
        self.assertTrue(next(iter(self.database()["containers"].values()))["State"]["Running"])
        self.assertFalse(any(row[0] in ("stop", "rm", "create") for row in self.database()["operations"][operations:]))
        (self.root / "state/snapshot-18000.json").unlink()
        self.assertNotEqual(self.call("stop", "PORT=18000").returncode, 51, "快照丢失但同名容器存在，不能报告已停止")
        self.assertTrue(next(iter(self.database()["containers"].values()))["State"]["Running"])

    def test_gpu_port_model_and_input_failures_cannot_create_a_service(self):
        for changes, arguments in (({"gpu_busy": True}, ()), ({"port_busy": True}, ()),
                                   ({"missing_image": True}, ()), ({}, ("GPUS=0,0,1,2",))):
            with self.subTest(changes=changes, arguments=arguments):
                self.database(**{"gpu_busy": False, "port_busy": False, "missing_image": False, **changes})
                result = self.start(*arguments)
                if result.returncode == 20:
                    self.wait(22)
                else:
                    self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.database()["containers"], {})
        self.database(gpu_busy=False, port_busy=False, missing_image=False)
        next(self.model.glob("*.safetensors")).unlink()
        result = self.start()
        if result.returncode == 20:
            self.wait(22)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.database()["containers"], {})

    def test_dead_service_cannot_reuse_old_ready_and_incomplete_config_cannot_restart(self):
        self.assertEqual(self.start().returncode, 20)
        self.wait()
        data = self.database()
        record = next(iter(data["containers"].values()))
        record["State"]["Running"] = False
        record["Config"]["Env"] = [value for value in record["Config"]["Env"] if not value.startswith("HOST=")]
        self.db.write_text(json.dumps(data))
        self.assertNotEqual(self.call("state", "PORT=18000").returncode, 0)
        before = self.database()["counter"]
        self.assertNotEqual(self.call("restart", "PORT=18000").returncode, 20)
        self.assertEqual(self.database()["counter"], before)

    def test_line22_has_host_ipc_and_keeps_original_configuration(self):
        self.select_line("22")
        self.assertEqual(self.start().returncode, 20)
        self.wait()
        record = next(iter(self.database()["containers"].values()))
        self.assertTrue(record["HostConfig"]["Privileged"])
        self.assertEqual(record["HostConfig"]["IpcMode"], "host")
        self.assertIn("MEM_FRACTION=0.78", record["Config"]["Env"])
        self.assertIn("22-sglang-bw100-tp4", record["Config"]["Cmd"])
        self.assertEqual(self.call("stop", "PORT=18000").returncode, 51)

    def test_container_command_reaches_service_only_after_successful_preparation(self):
        for line in ("21", "22"):
            with self.subTest(line=line):
                if line == "22":
                    self.select_line(line)
                self.assertEqual(self.start().returncode, 20)
                self.wait()
                record = next(iter(self.database()["containers"].values()))
                self.assertEqual(self.call("stop", "PORT=18000").returncode, 51)
                binaries = self.work / ("prepare-bin-" + line)
                binaries.mkdir()
                trace = binaries / "trace"
                python = binaries / "python3"
                python.write_text(
                    f"#!{sys.executable}\nimport os,sys\n"
                    "action = 'device' if sys.argv[1:] == ['-B',os.environ['Q4_TEST_ROOT']+'/runtime.py','device'] else 'preflight' if sys.argv[1:] == ['-B',os.environ['Q4_TEST_ROOT']+'/preflight.py',os.environ['Q4_TEST_ROOT']] else ''\n"
                    "if not action: sys.exit(99)\n"
                    "with open(os.environ['Q4_TEST_TRACE'],'a') as stream: stream.write(action+'\\n')\n"
                    "sys.exit(int(os.environ['Q4_TEST_'+action.upper()+'_RC']))\n"
                )
                python.chmod(0o755)
                configuration = self.manifest["config_dir"]
                (self.root / configuration / "serve.sh").write_text(
                    '#!/bin/bash\nprintf "service\\n" >> "$Q4_TEST_TRACE"\nexit 17\n'
                )
                # 只在测试中屏蔽宿主DTK初始化；设备、预检和服务均为显式替身。
                bash_env = binaries / "bash-env.sh"
                bash_env.write_text('function .() { if [ "$1" != /opt/dtk/env.sh ]; then builtin . "$@"; fi; }\n')
                arguments = [str(self.root) + value[4:] if value == "/kit" or value.startswith("/kit/") else value
                             for value in record["Config"]["Cmd"]]
                cases = [(0, 0, 17, ["device", *(["preflight"] if line == "22" else []), "service"]),
                         (19, 0, 19, ["device"])]
                if line == "22":
                    cases.append((0, 23, 23, ["device", "preflight"]))
                for device_rc, preflight_rc, expected_rc, expected_trace in cases:
                    trace.write_text("")
                    environment = {**self.environment, **dict(value.split("=", 1) for value in record["Config"]["Env"]),
                                   "PATH": str(binaries) + os.pathsep + self.environment["PATH"],
                                   "BASH_ENV": str(bash_env), "Q4_TEST_ROOT": str(self.root), "Q4_TEST_TRACE": str(trace),
                                   "Q4_TEST_DEVICE_RC": str(device_rc), "Q4_TEST_PREFLIGHT_RC": str(preflight_rc)}
                    result = subprocess.run(["bash", *arguments], env=environment,
                                            capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, expected_rc, result.stdout + result.stderr)
                    self.assertEqual(trace.read_text().splitlines(), expected_trace)

    def test_failed_worker_reports_the_actual_failed_stage(self):
        self.database(gpu_busy=True)
        self.assertEqual(self.start().returncode, 20)
        result = self.wait(22)
        self.assertIn("STAGE=KFD占用及宿主端口核对", result.stdout)
        self.assertIn("REASON=worker_rc_1", result.stdout)
        self.assertEqual(self.database()["containers"], {})

    def test_unreleased_handles_do_not_report_stopped_or_remove_evidence(self):
        self.assertEqual(self.start().returncode, 20)
        self.wait()
        self.database(resources_stuck=True)
        result = self.call("stop", "PORT=18000")
        self.assertEqual(result.returncode, 22, result.stdout + result.stderr)
        self.assertEqual(len(self.database()["containers"]), 1)
        snapshot = json.loads((self.root / "state/snapshot-18000.json").read_text())
        self.assertEqual(snapshot["state"], "FAILED")
        self.assertEqual(snapshot["reason"], "stop_resources_unproved")
        self.database(resources_stuck=False)
        self.assertEqual(self.call("stop", "PORT=18000").returncode, 51)

    def test_running_but_unattested_service_is_failed_not_ready(self):
        self.database(ready=False)
        self.assertEqual(self.start().returncode, 20)
        self.wait(22)
        self.assertTrue(next(iter(self.database()["containers"].values()))["State"]["Running"])
        self.assertNotEqual(self.call("state", "PORT=18000").returncode, 0)
        self.assertEqual(self.call("stop", "PORT=18000").returncode, 51)


if __name__ == "__main__":
    unittest.main()
