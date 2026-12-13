"""只被测试PATH包装器调用；未知命令失败，不回落到真实Docker。"""

import json
import os
from pathlib import Path
import sys


path = Path(os.environ["Q4_TEST_DOCKER_STATE"])
database = json.loads(path.read_text())
args = sys.argv[1:]
database["operations"].append(args)
containers = database["containers"]


def finish(code=0, value=None):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(database))
    temporary.replace(path)
    if value is not None:
        print(value if isinstance(value, str) else json.dumps(value))
    raise SystemExit(code)


def find(name):
    return next((row for row in containers.values() if name in (row["Id"], row["Name"].lstrip("/"))), None)


if args == ["info"]:
    finish(value={})
if args[:2] == ["image", "inspect"]:
    if database.get("missing_image"):
        finish(1)
    finish(value=[{"Id": "sha256:" + "b" * 64, "RepoDigests": [database["manifest"]["image"]]}])
if args[0] == "inspect":
    record = find(args[-1])
    finish(0 if record else 1, [record] if record else None)
if args[0] == "ps":
    finish(value="\n".join(row["Id"] for row in containers.values() if "-a" in args or row["State"]["Running"]))
if args[0] == "create":
    config = {"Labels": {}, "Env": []}
    host = {"NetworkMode": "default", "PortBindings": {}, "NanoCpus": 0, "Memory": 0,
            "PidsLimit": 0, "ShmSize": 67108864, "ReadonlyRootfs": False, "CapDrop": [],
            "SecurityOpt": [], "Privileged": False, "RestartPolicy": {"Name": "no"}, "AutoRemove": False}
    mounts = []
    name = ""
    index = 1
    while index < len(args):
        key = args[index]
        if key in ("--read-only", "--privileged"):
            host["ReadonlyRootfs" if key == "--read-only" else "Privileged"] = True
            index += 1
            continue
        if key.startswith("--init=") or key.startswith("--pull=") or key.startswith("--restart="):
            index += 1
            continue
        if not key.startswith("-"):
            config["Image"] = key
            config["Cmd"] = args[index + 1:]
            break
        value = args[index + 1]
        if key == "--name":
            name = value
        elif key == "--label":
            label, contents = value.split("=", 1)
            config["Labels"][label] = contents
        elif key in ("--env", "-e"):
            config["Env"].append(value)
        elif key in ("--volume", "-v"):
            source, target, mode = value.rsplit(":", 2)
            mounts.append({"Source": source, "Destination": target, "RW": mode != "ro"})
        elif key == "--network":
            host["NetworkMode"] = value
        elif key == "--ipc":
            host["IpcMode"] = value
        elif key == "--cpus":
            host["NanoCpus"] = int(float(value) * 10**9)
        elif key in ("--memory", "--shm-size"):
            unit = value[-1].lower()
            number = int(value[:-1]) * {"k": 1024, "m": 1024**2, "g": 1024**3}[unit] if unit in "kmg" else int(value)
            host["Memory" if key == "--memory" else "ShmSize"] = number
        elif key == "--pids-limit":
            host["PidsLimit"] = int(value)
        elif key in ("--cap-drop", "--security-opt"):
            host["CapDrop" if key == "--cap-drop" else "SecurityOpt"].append(value)
        index += 2
    database["counter"] += 1
    identifier = f"{database['counter']:064x}"
    containers[identifier] = {"Id": identifier, "Name": "/" + name, "Config": config,
                              "Image": "sha256:" + "b" * 64, "HostConfig": host, "Mounts": mounts,
                              "State": {"Running": False, "Pid": 0}}
    finish(value=identifier)
if args[0] in ("start", "stop", "rm", "update", "top", "exec", "logs"):
    name = args[-1] if args[0] in ("stop", "rm", "update", "logs") else args[1]
    record = find(name)
    if not record:
        finish(1)
    if args[0] == "start":
        record["State"] = {"Running": True, "Pid": 8800}
        finish(value=record["Id"])
    if args[0] == "stop":
        record["State"] = {"Running": False, "Pid": 0}
        finish(value=record["Id"])
    if args[0] == "rm":
        if record["State"]["Running"] or "-f" in args:
            finish(1)
        del containers[record["Id"]]
        finish(value=record["Id"])
    if args[0] == "update":
        finish(value=record["Id"])
    if args[0] == "top":
        finish(value="PID\n8800" if record["State"]["Running"] else "PID")
    if args[0] == "logs":
        finish(value="测试服务日志：不代表真实引擎运行")
    if not record["State"]["Running"] or not database["ready"]:
        finish(1)
    finish(value={"fixture": True, "socket_owned": True})
finish(2, "测试替身不支持该Docker调用：" + repr(args))
