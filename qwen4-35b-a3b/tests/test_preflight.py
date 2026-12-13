"""预检记录只验证包装边界，不在本地导入torch或运行上游GPU代码。"""

import importlib.util
from pathlib import Path
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/preflight.py"


class PreflightTest(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("qwen4_preflight", SCRIPT)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

    def test_architecture_skip_is_not_counted_as_pass(self):
        records = []
        original = lambda *args: (0, "SKIP：这张卡是gfx936，不是gfx928", "")
        wrapped = self.module.record_run(original, records)
        self.assertEqual(wrapped(["python3", "/kit/qsa_gfx928_test.py"], {}, "/tmp", 30)[0], 0)
        self.assertEqual(records[0]["outcome"], "skipped")
        self.assertEqual(records[0]["check"], "qsa_gfx928_test.py")

    def test_unexpected_exit_and_timeout_cannot_disappear_in_upstream_summary(self):
        for code in (124, -11, 7):
            with self.subTest(code=code):
                records = []
                wrapped = self.module.record_run(lambda *args: (code, "", "超时或异常退出"), records)
                wrapped(["python3", "/kit/hc_norm_gate_test.py"], {}, "/tmp", 30)
                self.assertEqual(records[0]["outcome"], "failed")
                self.assertTrue(records[0]["unhandled_exit"])

    def test_hc_must_really_pass_not_skip(self):
        for output, expected in (("结果：全部通过", True), ("没有可用的HIP显卡，跳过", False)):
            records = []
            wrapped = self.module.record_run(lambda *args: (0, output, ""), records)
            wrapped(["python3", "/kit/hc_norm_gate_test.py"], {}, "/tmp", 30)
            self.assertEqual(self.module.complete(0, records), expected)


if __name__ == "__main__":
    unittest.main()
