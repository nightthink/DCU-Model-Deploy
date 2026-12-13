#!/usr/bin/env python3
"""调用固定上游的apply及完整preflight，区分跳过、失败和实际通过。"""

import importlib.util
import json
from pathlib import Path
import re
import sys


def record_run(original, records):
    def observed(command, env, cwd, timeout=1800):
        result = original(command, env, cwd, timeout)
        code, stdout, stderr = result
        check = Path(command[1]).name if len(command) > 1 else str(command[0])
        skipped = bool(re.search(r"SKIP|跳过", stdout + stderr))
        outcome = "failed" if code else ("skipped" if skipped else "passed")
        row = {"check": check, "outcome": outcome, "exit_code": code,
               "unhandled_exit": code not in (0, 1, 2)}
        records.append(row)
        print("预检项：" + json.dumps(row, ensure_ascii=False), flush=True)
        return result
    return observed


def complete(code, records):
    return code == 0 and not any(row["unhandled_exit"] for row in records) and any(
        row["check"] == "hc_norm_gate_test.py" and row["outcome"] == "passed" for row in records
    )


def main():
    root = Path(sys.argv[1]).resolve() / "third_party/qwen4-port"
    spec = importlib.util.spec_from_file_location("qwen4_reference_port", root / "port.py")
    port = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(port)
    # 未知基线由原apply整体拒绝；不传force，不更换上游生产文件或数值阈值。
    if port.main(["apply"]) != 0:
        return 1
    records = []
    port.run = record_run(port.run, records)
    code = port.main(["preflight"])
    ok = complete(code, records)
    print("预检汇总：" + json.dumps({"passed": ok, "checks": records}, ensure_ascii=False), flush=True)
    if not ok:
        print("预检未通过：上游阻塞、异常退出或HC没有实际通过；跳过项不计通过。", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ImportError, ValueError) as error:
        print("预检准备失败：" + str(error), file=sys.stderr)
        raise SystemExit(1)
