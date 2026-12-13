"""在临时假安装目录验证固定上游的基线拒绝，不执行GPU或修改实际安装。"""

import hashlib
import importlib.util
from pathlib import Path
import shutil
import tempfile
import unittest


REFERENCE = Path(__file__).resolve().parents[1] / "third_party/qwen4-port"


class ReferenceTest(unittest.TestCase):
    def test_unknown_baseline_is_all_or_nothing_and_known_baseline_applies(self):
        with tempfile.TemporaryDirectory(prefix="qwen4-baseline-", dir="/tmp/opencode") as temporary:
            work = Path(temporary)
            installed = work / "sglang"
            shutil.copytree(REFERENCE / "base", installed)
            (installed / "__init__.py").write_text("")
            (installed / "version.py").write_text('__version__="0.5.18"\n')
            target = next(path for path in (REFERENCE / "base").rglob("*.py"))
            relative = target.relative_to(REFERENCE / "base")
            (installed / relative).write_text("# 夹具：未知的第三方改动，不能覆盖。\n")
            before = {path.relative_to(installed): hashlib.sha256(path.read_bytes()).hexdigest()
                      for path in installed.rglob("*") if path.is_file()}
            spec = importlib.util.spec_from_file_location("qwen4_port_fixture", REFERENCE / "port.py")
            port = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(port)
            port.STATE_DIR = str(work / "backups")
            self.assertEqual(port.main(["--sglang-root", str(installed), "apply"]), 1)
            after = {path.relative_to(installed): hashlib.sha256(path.read_bytes()).hexdigest()
                     for path in installed.rglob("*") if path.is_file()}
            self.assertEqual(before, after, "有一个未知基线时，不得先写其它文件")
            shutil.copyfile(target, installed / relative)
            self.assertEqual(port.main(["--sglang-root", str(installed), "apply"]), 0)
            production = list((REFERENCE / "files").rglob("*.py"))
            self.assertEqual(len(production), 40)
            for source in production:
                self.assertEqual(source.read_bytes(), (installed / source.relative_to(REFERENCE / "files")).read_bytes())


if __name__ == "__main__":
    unittest.main()
