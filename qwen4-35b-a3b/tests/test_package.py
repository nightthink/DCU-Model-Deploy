"""验证独立包的交付合同，不启动Docker、GPU或真实服务。"""

import ast
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
from types import SimpleNamespace
import unittest


MODEL = Path(__file__).resolve().parents[1]
REPO = MODEL.parent
LINES = {"21": "21-vllm-bw100-tp4", "22": "22-sglang-bw100-tp4"}


class PackageTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="qwen4-package-", dir="/tmp/opencode")
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)
        self.environment = {
            **os.environ,
            "PYTHONDONTWRITEBYTECODE": "1",
            "SOURCE_REPO": "DCU-Model-Deploy",
            "SOURCE_COMMIT": "a6f34d92408d3da88d9b967dbccbd55769652102",
            "SOURCE_EPOCH": "1797120000",
        }

    def build(self, line, output, source=MODEL):
        output.mkdir()
        result = subprocess.run(
            ["bash", str(source / "build_package.sh"), line, str(output)],
            env=self.environment, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        archives = sorted(output.glob("*.tar.gz"))
        self.assertEqual(len(archives), 1, "单线构建必须恰好生成一个压缩包")
        return archives[0]

    def unpack(self, archive, destination):
        destination.mkdir()
        with tarfile.open(archive) as bundle:
            bundle.extractall(destination, filter="data")
        roots = list(destination.iterdir())
        self.assertEqual(len(roots), 1, "压缩包必须只有一个包根目录")
        return roots[0]

    def test_line21_is_self_contained_and_shared_sources_are_unchanged(self):
        root = self.unpack(self.build("21", self.work / "out"), self.work / "unpack")
        self.assertEqual((root / ".primary").read_text().strip(), LINES["21"])
        manifest = json.loads((root / "MANIFEST.json").read_text())
        self.assertEqual(manifest["kit"]["line"], "21")
        self.assertEqual(manifest["source"]["commit"], self.environment["SOURCE_COMMIT"])
        self.assertEqual(manifest["context_length"], 1048576)
        self.assertEqual(manifest["defaults"]["HOST"], "0.0.0.0")
        self.assertEqual(manifest["defaults"]["PORT"], 8000)
        self.assertFalse((root / LINES["22"]).exists(), "21包不能夹带22线")
        self.assertFalse((root / "third_party/qwen4-port").exists(), "21包不依赖22线适配")
        self.assertFalse((root / "preflight.py").exists(), "21包不能夹带22线专用预检")
        declared = {item["path"]: item["sha256"] for item in manifest["files"]}
        actual = {
            path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file() and path.name != "MANIFEST.json"
        }
        self.assertEqual(declared, actual, "清单须覆盖实际入包文件且摘要一致")
        for relative in ("common/contract.sh", "common/lifecycle.sh", "lib/carrier.sh", "lib/stages.sh"):
            self.assertEqual(
                (root / relative).read_bytes(),
                (REPO / "qwen3.8-27b/scripts" / relative).read_bytes(),
                "共享文件必须原样复用：" + relative,
            )
        # 解包入口在没有模型、GPU和Docker服务时也必须可以只读查询。
        before = {str(path): path.stat().st_mtime_ns for path in root.rglob("*")}
        checked = subprocess.run(
            ["bash", str(root / "up.sh"), "state"], cwd=self.work,
            capture_output=True, text=True, timeout=10, env=self.environment,
        )
        self.assertEqual(checked.returncode, 51, checked.stdout + checked.stderr)
        self.assertIn("STATE=STOPPED", checked.stdout)
        self.assertEqual(before, {str(path): path.stat().st_mtime_ns for path in root.rglob("*")})

    def test_same_inputs_produce_identical_archive_bytes(self):
        for line in ("21", "22"):
            with self.subTest(line=line):
                first = self.build(line, self.work / ("first-" + line))
                second = self.build(line, self.work / ("second-" + line))
                self.assertEqual(first.name, second.name)
                self.assertEqual(first.read_bytes(), second.read_bytes(), "同输入构建应字节一致")

    def test_changed_selected_source_changes_version_without_a_fake_commit(self):
        copy = self.work / "repository"
        source = copy / MODEL.name
        shutil.copytree(MODEL, source, ignore=shutil.ignore_patterns("__pycache__", "state", "logs", "third_party", LINES["22"]))
        for relative in ("common/contract.sh", "common/lifecycle.sh", "lib/carrier.sh", "lib/stages.sh"):
            target = copy / "qwen3.8-27b/scripts" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / "qwen3.8-27b/scripts" / relative, target)
        shutil.copy2(REPO / "LICENSE", copy / "LICENSE")
        first = self.build("21", self.work / "before", source)
        serve = source / LINES["21"] / "serve.sh"
        serve.write_text(serve.read_text() + "\n# 测试：本线源码内容发生变化。\n")
        second = self.build("21", self.work / "after", source)
        self.assertNotEqual(first.name, second.name, "同HEAD的不同内容必须有不同包身份")
        root = self.unpack(second, self.work / "changed")
        self.assertEqual(
            json.loads((root / "MANIFEST.json").read_text())["source"]["commit"],
            self.environment["SOURCE_COMMIT"],
        )

    def test_invalid_line_does_not_produce_an_archive(self):
        result = subprocess.run(
            ["bash", str(MODEL / "build_package.sh"), "20", str(self.work)],
            env=self.environment, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 2, "必须因无效线号拒绝，而不是入口缺失或崩溃")
        self.assertEqual(list(self.work.glob("*.tar.gz")), [])

    def test_line22_keeps_production_sources_and_discloses_two_adaptations(self):
        root = self.unpack(self.build("22", self.work / "out"), self.work / "unpack")
        self.assertFalse((root / LINES["21"]).exists())
        self.assertTrue((root / "third_party/APACHE-2.0.txt").is_file())
        self.assertTrue((root / "THIRD_PARTY_NOTICES.md").is_file())
        lock = json.loads((root / "third_party/reference-lock.json").read_text())
        production = [row for row in lock["files"] if row["path"].startswith("qwen4-port/files/")]
        self.assertEqual(len(production), 40)
        for row in production:
            self.assertEqual(hashlib.sha256((root / "third_party" / row["path"]).read_bytes()).hexdigest(), row["sha256"])
        adaptations = json.loads((root / "ADAPTATIONS.json").read_text())
        self.assertEqual({row["path"] for row in adaptations["files"]}, {
            "qwen4-port/tests/hc_norm_gate_test.py", "qwen4-port/dcu/start_qwen4.sh",
        })
        test = (root / "third_party/qwen4-port/tests/hc_norm_gate_test.py").read_text()
        notice = "# DCU-Model-Deploy修改：仅修正HC自检比较对象，保留原阈值与40个生产文件。\n"
        self.assertEqual(hashlib.sha256(test.replace(notice, "").encode()).hexdigest(),
                         "9947f695066e1da40c060b40e2e20088e7a1e5bb50a46e872e587cc7f5d67f30")
        # 只执行比较谓词的正反例，不导入torch，不把它当GPU数值验证。
        predicate = next(node.args[0] for node in ast.walk(ast.parse(test))
                         if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                         and node.func.id == "check" and len(node.args) == 2
                         and isinstance(node.args[1], ast.Constant)
                         and node.args[1].value == "留下的归一化和 b 自己算的逐位相同、门控相同")
        code = compile(ast.Expression(predicate), "HC比较谓词", "eval")
        values = {"torch": SimpleNamespace(equal=lambda left, right: left == right),
                  "pend": [None, None, None, 1.0, 0.5], "n_b": 1.0, "g_b": 0.5}
        self.assertTrue(eval(code, {"__builtins__": {}}, values))
        for index, value in ((3, 1.01), (4, 0.5005)):
            changed = {**values, "pend": list(values["pend"])}
            changed["pend"][index] = value
            self.assertFalse(eval(code, {"__builtins__": {}}, changed), "对象复用的逐位比较不得放宽阈值")

    def test_both_packages_have_complete_manifests_parseable_sources_and_local_links(self):
        import re
        for line in ("21", "22"):
            with self.subTest(line=line):
                root = self.unpack(self.build(line, self.work / ("out-" + line)), self.work / ("unpack-" + line))
                manifest = json.loads((root / "MANIFEST.json").read_text())
                declared = {row["path"]: row["sha256"] for row in manifest["files"]}
                actual = {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                          for path in root.rglob("*") if path.is_file() and path.name != "MANIFEST.json"}
                self.assertEqual(declared, actual)
                for path in root.rglob("*.py"):
                    ast.parse(path.read_text(), filename=str(path))
                for path in root.rglob("*.sh"):
                    checked = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True, timeout=5)
                    self.assertEqual(checked.returncode, 0, checked.stderr)
                for path in (root / "README.md", root / LINES[line] / "README.md", root / "docs/deployment-contract.md"):
                    for href in re.findall(r"\[[^\]]*\]\(([^)]+)\)", path.read_text()):
                        if not href.startswith(("http://", "https://", "#")):
                            self.assertTrue((path.parent / href.split("#", 1)[0]).exists(), str(path) + " -> " + href)


if __name__ == "__main__":
    unittest.main()
