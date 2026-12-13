"""只用PATH中的替身检查正式引擎参数，不加载引擎或模型。"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


MODEL = Path(__file__).resolve().parents[1]


class VllmArgumentsTest(unittest.TestCase):
    def test_default_and_overridden_bind_preserve_native_model_parameters(self):
        with tempfile.TemporaryDirectory(prefix="qwen4-argv-", dir="/tmp/opencode") as directory:
            work = Path(directory)
            executable = work / "vllm"
            executable.write_text(
                f"#!{sys.executable}\nimport json, os, sys\n"
                "print(json.dumps({'argv':sys.argv[1:], 'qsa':os.environ.get('HCU_QWEN4_QSA_PREDECODED')}))\n"
            )
            executable.chmod(0o755)
            for override in ({}, {"HOST": "192.0.2.10", "PORT": "18000"}):
                with self.subTest(override=override):
                    environment = {**os.environ, "PATH": str(work) + os.pathsep + os.environ["PATH"],
                                   "MODEL_PATH": "/model", **override}
                    if not override:
                        environment.pop("HOST", None)
                        environment.pop("PORT", None)
                    result = subprocess.run(
                        ["bash", str(MODEL / "21-vllm-bw100-tp4/serve.sh")],
                        env=environment, capture_output=True, text=True, timeout=10,
                    )
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    record = json.loads(result.stdout)
                    arguments = record["argv"]
                    self.assertEqual(arguments[:2], ["serve", "/model"])
                    for key, value in {
                        "--host": override.get("HOST", "0.0.0.0"),
                        "--port": override.get("PORT", "8000"),
                        "--tensor-parallel-size": "4", "--dtype": "bfloat16",
                        "--max-model-len": "1048576", "--tokenizer-mode": "qwen4",
                    }.items():
                        self.assertEqual(arguments[arguments.index(key) + 1], value)
                    self.assertEqual(record["qsa"], "0")
                    self.assertNotIn("--language-model-only", arguments)
                    self.assertNotIn("--load-format", arguments)


class SglangArgumentsTest(unittest.TestCase):
    def test_foreground_entry_preserves_parameters_and_service_exit_code(self):
        with tempfile.TemporaryDirectory(prefix="qwen4-sglang-", dir="/tmp/opencode") as directory:
            work = Path(directory)
            output = work / "out"
            built = subprocess.run(
                ["bash", str(MODEL / "build_package.sh"), "22", str(output)],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            import tarfile
            with tarfile.open(next(output.glob("*.tar.gz"))) as archive:
                archive.extractall(work / "unpack", filter="data")
            root = work / "unpack/q4-kit-22"
            model = work / "model"
            model.mkdir()
            (model / "config.json").write_text("{}")
            binaries = work / "bin"
            binaries.mkdir()
            python = binaries / "python3"
            python.write_text(
                f"#!{sys.executable}\nimport json,sys\n"
                "if sys.argv[1:3] == ['-m','sglang.launch_server']:\n"
                " print('FINAL '+json.dumps(sys.argv[3:])); sys.exit(17)\n"
            )
            python.chmod(0o755)
            timeout = binaries / "timeout"
            timeout.write_text(
                f"#!{sys.executable}\nimport os,sys\n"
                "if sys.argv[1:3] == ['3','bash']: sys.exit(1)\n"
                f"os.execv({shutil.which('timeout')!r}, ['timeout',*sys.argv[1:]])\n"
            )
            timeout.chmod(0o755)
            result = subprocess.run(
                ["bash", str(root / "22-sglang-bw100-tp4/serve.sh")],
                env={**os.environ, "PATH": str(binaries) + os.pathsep + os.environ["PATH"],
                     "MODEL_PATH": str(model), "HIP_VISIBLE_DEVICES": "0,1,2,3",
                     "SGLANG_ROOT": str(work / "fake-installed-sglang"), "PYTHON_BIN": str(python),
                     "HOST": "192.0.2.11", "PORT": "30422"},
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(result.returncode, 17, result.stdout + result.stderr)
            arguments = json.loads(next(line[6:] for line in result.stdout.splitlines() if line.startswith("FINAL ")))
            for key, value in {"--host": "192.0.2.11", "--port": "30422", "--tp": "4",
                               "--dtype": "bfloat16", "--context-length": "1048576",
                               "--mem-fraction-static": "0.78", "--served-model-name": "Qwen4-35B-A3B"}.items():
                self.assertEqual(arguments[arguments.index(key) + 1], value)
                self.assertEqual(arguments.count(key), 1)
            self.assertNotIn("--language-model-only", arguments)
            self.assertNotIn("--load-format", arguments)


if __name__ == "__main__":
    unittest.main()
