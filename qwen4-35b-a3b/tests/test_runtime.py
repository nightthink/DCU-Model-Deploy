"""用小文件及Docker原生JSON夹具验证核验与恢复，不接触真实设备。"""

import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest


MODEL = Path(__file__).resolve().parents[1]


def load_runtime():
    spec = importlib.util.spec_from_file_location("qwen4_runtime", MODEL / "scripts/runtime.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def container_fixture(manifest, port="18000", launch="launch-a"):
    version = manifest["kit"]["id"] + ":" + manifest["kit"]["version"]
    env = {"HOST": "0.0.0.0", "PORT": port, "HIP_VISIBLE_DEVICES": "0,1,2,3",
           "MODEL_PATH": "/model", "IMAGE_REFERENCE": manifest["image"],
           "COMMAND_TIMEOUT": "10", "MODEL_TIMEOUT": "30", "START_TIMEOUT": "20",
           "REQUEST_TIMEOUT": "5", "STOP_TIMEOUT": "10", "PREPARE_TIMEOUT": "20"}
    return {"Id": "a" * 64, "Image": "sha256:" + "b" * 64, "Name": "/test-qwen4",
            "Config": {"Image": "sha256:" + "b" * 64,
                       "Labels": {"publisher": "01ma", "pkg": version, "line": manifest["kit"]["line"],
                                  "launch_id": launch, "port": port},
                       "Env": [key + "=" + value for key, value in env.items()]},
            "HostConfig": {"NetworkMode": "host", "PortBindings": {}, "NanoCpus": 8000000000,
                           "Memory": 128 * 1024**3, "PidsLimit": 512, "ShmSize": 67108864,
                           "ReadonlyRootfs": True, "CapDrop": ["ALL"],
                           "SecurityOpt": ["no-new-privileges"], "Privileged": False,
                           "RestartPolicy": {"Name": "no"}, "AutoRemove": False},
            "Mounts": [{"Destination": "/model", "Source": "/operator/model", "RW": False},
                       {"Destination": "/kit", "Source": "/operator/kit", "RW": False}],
            "State": {"Running": True, "Pid": 1234}}


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        self.module = load_runtime()
        self.manifest = {"kit": {"id": "q4-kit-21", "line": "21", "version": "fixture"},
                         "image": "vendor@sha256:" + "c" * 64}

    def test_file_identity_uses_content_not_existence_and_does_not_write(self):
        with tempfile.TemporaryDirectory(dir="/tmp/opencode") as temporary:
            root = Path(temporary)
            value = b"fixture model content"
            path = root / "weight"
            path.write_bytes(value)
            rows = [{"path": "weight", "size": len(value), "hash_kind": "sha256",
                     "digest": hashlib.sha256(value).hexdigest()}]
            self.module.verify_files(root, rows)
            path.write_bytes(b"X" * len(value))
            with self.assertRaisesRegex(ValueError, "摘要"):
                self.module.verify_files(root, rows)
            path.unlink()
            with self.assertRaises((ValueError, FileNotFoundError)):
                self.module.verify_files(root, rows)

    def test_git_blob_identity_and_unsafe_manifest_path(self):
        with tempfile.TemporaryDirectory(dir="/tmp/opencode") as temporary:
            root = Path(temporary)
            (root / "config").write_bytes(b"{}")
            row = {"path": "config", "size": 2, "hash_kind": "git-blob-sha1",
                   "digest": hashlib.sha1(b"blob 2\0{}").hexdigest()}
            self.module.verify_files(root, [row])
            with self.assertRaisesRegex(ValueError, "路径"):
                self.module.verify_files(root, [{**row, "path": "../config"}])

    def test_recovery_reads_effective_resources_and_model_mount(self):
        record = container_fixture(self.manifest)
        config = self.module.recover(record, self.manifest, "launch-a", "18000")
        self.assertEqual(config["MODEL_DIR"], "/operator/model")
        self.assertEqual(config["HOST"], "0.0.0.0")
        self.assertEqual(config["IMAGE"], record["Image"], "重启锁定实际镜像ID，不重新解析可变tag")
        self.assertEqual(config["CPUS"], "8")
        self.assertEqual(config["MEMORY"], str(128 * 1024**3))
        self.assertEqual(config["PIDS"], "512")
        self.assertEqual(config["SHM_SIZE"], "67108864")

    def test_recovery_refuses_missing_or_conflicting_evidence(self):
        original = container_fixture(self.manifest)
        variants = []
        for key, value in (("launch_id", "other"), ("pkg", "other"), ("publisher", "other"), ("port", "18001")):
            changed = copy.deepcopy(original)
            changed["Config"]["Labels"][key] = value
            variants.append(changed)
        changed = copy.deepcopy(original)
        changed["Config"]["Env"] = [item for item in changed["Config"]["Env"] if not item.startswith("HOST=")]
        variants.append(changed)
        changed = copy.deepcopy(original)
        changed["Mounts"][0]["RW"] = True
        variants.append(changed)
        for changed in variants:
            with self.subTest(record=changed), self.assertRaises(ValueError):
                self.module.recover(changed, self.manifest, "launch-a", "18000")

    def test_device_check_requires_four_actual_gfx936_devices(self):
        for count, arch, valid in ((4, "gfx936:sramecc+", True), (3, "gfx936", False), (4, "gfx928", False)):
            backend = SimpleNamespace(is_available=lambda: True, device_count=lambda: count,
                                      get_device_properties=lambda index: SimpleNamespace(gcnArchName=arch, name="fixture"))
            if valid:
                self.assertEqual(len(self.module.check_devices(backend)), 4)
            else:
                with self.assertRaises(ValueError):
                    self.module.check_devices(backend)

    def test_server_arguments_reject_lower_context_and_language_only(self):
        argv = ["python3", "-m", "sglang.launch_server", "--model-path", "/model", "--host", "0.0.0.0",
                "--port", "18000", "--tp", "4", "--dtype", "bfloat16", "--context-length", "1048576",
                "--default-chat-template-kwargs", '{"enable_thinking":false}']
        self.module.check_arguments(argv, "sglang", "0.0.0.0", "18000")
        for changed in (["65536" if item == "1048576" else item for item in argv], [*argv, "--language-model-only"]):
            with self.assertRaises(ValueError):
                self.module.check_arguments(changed, "sglang", "0.0.0.0", "18000")

    def test_listener_must_match_bind_address_and_belong_to_this_pid_namespace(self):
        with tempfile.TemporaryDirectory(dir="/tmp/opencode") as temporary:
            proc = Path(temporary)
            (proc / "net").mkdir()
            (proc / "net/tcp").write_text("header\n0: 00000000:4650 00000000:0000 0A 0:0 0:0 0 0 0 42\n")
            descriptors = proc / "1/fd"
            descriptors.mkdir(parents=True)
            self.assertFalse(self.module.owns_listener("0.0.0.0", "18000", proc))
            (descriptors / "5").symlink_to("socket:[42]")
            self.assertTrue(self.module.owns_listener("0.0.0.0", "18000", proc))
            self.assertFalse(self.module.owns_listener("127.0.0.1", "18000", proc))

    def test_positive_fractional_cpu_is_a_valid_resource_configuration(self):
        config = self.module.recover(container_fixture(self.manifest), self.manifest, "launch-a", "18000")
        with tempfile.TemporaryDirectory(dir="/tmp/opencode") as temporary:
            config.update(MODEL_DIR=temporary, CPUS="0.5")
            self.assertEqual(self.module.normalize(config)["CPUS"], "0.5")


if __name__ == "__main__":
    unittest.main()
