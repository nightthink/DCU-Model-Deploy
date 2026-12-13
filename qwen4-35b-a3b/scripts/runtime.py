#!/usr/bin/env python3
"""Qwen4包的资产核验和容器实况读取；不另存运行配置。"""

import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
import sys
from urllib.error import URLError
from urllib.request import Request, urlopen


TIMEOUTS = ("COMMAND_TIMEOUT", "MODEL_TIMEOUT", "START_TIMEOUT", "REQUEST_TIMEOUT", "STOP_TIMEOUT", "PREPARE_TIMEOUT")
ROOT = Path(__file__).resolve().parent
FIELDS = ("MODEL_DIR", "GPUS", "HOST", "PORT", "IMAGE", "IMAGE_REFERENCE", "CPUS", "MEMORY", "PIDS", "SHM_SIZE", "MEM_FRACTION", *TIMEOUTS)


def validate_model_manifest(model):
    rows = model["files"]
    names = {row["path"] for row in rows}
    shards = {f"model-{index:05d}-of-00033.safetensors" for index in range(1, 34)}
    required = {"config.json", "model.safetensors.index.json", "tokenizer_config.json",
                "encoding_qwen4.py", "processing_qwen4.py", "preprocessor_config.json", "tiktoken.model"}
    if (model["repository"] != "Qwen/Qwen4-35B-A3B" or model["revision"] != "c93e56b88723044caa5fb44d752795e41f7a0cc8"
            or model["weight_shards"] != 33 or len(names) != len(rows) or not required.issubset(names)
            or shards != {name for name in names if name.endswith(".safetensors")}):
        raise ValueError("固定模型清单身份、33分片或运行文件不完整")
    for row in rows:
        length = 64 if row["hash_kind"] == "sha256" else (40 if row["hash_kind"] == "git-blob-sha1" else 0)
        if type(row["size"]) is not int or row["size"] <= 0 or not length or not re.fullmatch(r"[0-9a-f]{%s}" % length, row["digest"]):
            raise ValueError("模型清单的长度或摘要无效")


def verify_files(root, rows):
    root = Path(root)
    for row in rows:
        relative = Path(row["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("清单路径不安全")
        path = root / relative
        size = path.stat().st_size
        if size != row["size"]:
            raise ValueError("资产长度不符：" + row["path"])
        kind = row["hash_kind"]
        if kind not in ("sha256", "git-blob-sha1"):
            raise ValueError("未知资产摘要算法")
        digest = hashlib.sha256() if kind == "sha256" else hashlib.sha1()
        if kind == "git-blob-sha1":
            digest.update(b"blob " + str(size).encode() + b"\0")
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(4 * 1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != row["digest"]:
            raise ValueError("资产摘要不符：" + row["path"])


def owned(record, manifest, launch_id, port):
    expected = {"publisher": "01ma", "line": manifest["kit"]["line"], "port": str(port),
                "launch_id": launch_id,
                "pkg": manifest["kit"]["id"] + ":" + manifest["kit"]["version"]}
    if not launch_id or any(record["Config"]["Labels"].get(key) != value for key, value in expected.items()):
        raise ValueError("容器标签与包／快照归属不符")
    if not re.fullmatch(r"[0-9a-f]{64}", record["Id"]):
        raise ValueError("容器ID无效")


def recover(record, manifest, launch_id, port):
    owned(record, manifest, launch_id, port)
    env = dict(item.split("=", 1) for item in record["Config"]["Env"])
    required = ("HOST", "PORT", "HIP_VISIBLE_DEVICES", "MODEL_PATH", "IMAGE_REFERENCE", *TIMEOUTS)
    if any(not env.get(key) for key in required):
        raise ValueError("原容器缺少实际配置，不能用默认值恢复")
    if env["PORT"] != str(port) or env["MODEL_PATH"] != "/model" or "HSA_OVERRIDE_GFX_VERSION" in env:
        raise ValueError("原容器的端口、模型位置或架构环境不符")
    mounts = {row["Destination"]: row for row in record["Mounts"]}
    if any(target not in mounts or mounts[target]["RW"] for target in ("/model", "/kit")):
        raise ValueError("模型与包必须是已记录的只读挂载")
    host = record["HostConfig"]
    if (host["NetworkMode"] != "host" or host.get("PortBindings") or host.get("AutoRemove")
            or host["RestartPolicy"]["Name"] not in ("", "no")):
        raise ValueError("原容器网络、回收或重启策略不符")
    if manifest["kit"]["line"] == "21":
        if (not host["ReadonlyRootfs"] or host.get("Privileged") or "ALL" not in host["CapDrop"]
                or not any(value.startswith("no-new-privileges") for value in host["SecurityOpt"])):
            raise ValueError("21线隔离配置不符")
    elif not host["Privileged"] or host["IpcMode"] != "host" or host.get("Init"):
        raise ValueError("22线兼容配置不符")
    nano = int(host["NanoCpus"])
    cpus = str(nano // 10**9) + ("." + f"{nano % 10**9:09d}".rstrip("0") if nano % 10**9 else "")
    if any(int(host[key]) <= 0 for key in ("NanoCpus", "Memory", "PidsLimit", "ShmSize")):
        raise ValueError("原容器资源配置缺失或无界")
    result = {"MODEL_DIR": mounts["/model"]["Source"], "GPUS": env["HIP_VISIBLE_DEVICES"],
              "HOST": env["HOST"], "PORT": env["PORT"], "IMAGE": record["Image"],
              "IMAGE_REFERENCE": env["IMAGE_REFERENCE"], "CPUS": cpus,
              "MEMORY": str(host["Memory"]), "PIDS": str(host["PidsLimit"]), "SHM_SIZE": str(host["ShmSize"])}
    result.update({key: env[key] for key in TIMEOUTS})
    if manifest["kit"]["line"] == "22":
        if "MEM_FRACTION" not in env:
            raise ValueError("22线缺少原显存比例")
        result["MEM_FRACTION"] = env["MEM_FRACTION"]
    return result


def check_devices(backend):
    if not backend.is_available() or backend.device_count() != 4:
        raise ValueError("必须实际可见四张GPU，不能以环境变量中的卡数代替")
    devices = [backend.get_device_properties(index) for index in range(4)]
    if any(getattr(device, "gcnArchName", "").split(":", 1)[0] != "gfx936" for device in devices):
        raise ValueError("所选GPU不是四张gfx936，拒绝架构伪装或替代卡")
    return [{"index": index, "name": device.name, "arch": device.gcnArchName} for index, device in enumerate(devices)]


def check_arguments(argv, engine, host, port):
    expected = {"--host": host, "--port": str(port), "--dtype": "bfloat16"}
    expected.update({"--tensor-parallel-size": "4", "--max-model-len": "1048576"} if engine == "vllm"
                    else {"--tp": "4", "--context-length": "1048576", "--model-path": "/model"})
    for key, value in expected.items():
        if argv.count(key) != 1 or argv[argv.index(key) + 1:argv.index(key) + 2] != [value]:
            raise ValueError("运行进程参数不符：" + key)
    if (engine == "vllm" and ("serve" not in argv or argv[argv.index("serve") + 1] != "/model")):
        raise ValueError("运行进程模型不符")
    if any(flag in argv for flag in ("--language-model-only", "--load-format", "--quantization", "--speculative-algorithm")):
        raise ValueError("进程使用了偏离完整BF16多模态目标的参数")
    key = "--default-chat-template-kwargs"
    if argv.count(key) != 1 or json.loads(argv[argv.index(key) + 1]).get("enable_thinking") is not False:
        raise ValueError("运行进程没有固定非思考模式")


def normalize(values):
    if any(key not in FIELDS for key in values):
        raise ValueError("不支持该配置键")
    if not re.fullmatch(r"[0-9]+(?:,[0-9]+){3}", values["GPUS"]) or len(set(map(int, values["GPUS"].split(",")))) != 4:
        raise ValueError("GPUS必须显式指定四张不同的卡")
    values["GPUS"] = ",".join(map(str, sorted(map(int, values["GPUS"].split(",")))))
    parts = values["HOST"].split(".")
    if len(parts) != 4 or any(not re.fullmatch(r"[0-9]{1,3}", part) or int(part) > 255 for part in parts):
        raise ValueError("HOST必须是有效IPv4地址")
    values["HOST"] = ".".join(str(int(part)) for part in parts)
    if not values["PORT"].isdigit() or not 1 <= int(values["PORT"]) <= 65535:
        raise ValueError("PORT必须在1至65535之间")
    values["PORT"] = str(int(values["PORT"]))
    model = Path(values["MODEL_DIR"]).resolve(strict=True)
    if not model.is_dir() or any(char in str(model) for char in (":", "\n", "\r")):
        raise ValueError("MODEL_DIR必须是可读目录，且不能包含Docker卷语法中的冒号或换行")
    values["MODEL_DIR"] = str(model)
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,9})?", values["CPUS"]) or float(values["CPUS"]) <= 0:
        raise ValueError("CPUS必须是正数，最多九位小数")
    values["CPUS"] = values["CPUS"].rstrip("0").rstrip(".") if "." in values["CPUS"] else values["CPUS"]
    for key in ("MEMORY", "SHM_SIZE"):
        if key == "SHM_SIZE" and not values.get(key):
            continue
        match = re.fullmatch(r"([1-9][0-9]*)([kKmMgGtT]?)", values[key])
        if not match:
            raise ValueError(key + "必须为正整数bytes或k/m/g/t单位")
        values[key] = str(int(match[1]) * 1024**("kmgt".index(match[2].lower()) + 1) if match[2] else int(match[1]))
    for key in ("PIDS", *TIMEOUTS):
        if not values[key].isdigit() or int(values[key]) <= 0:
            raise ValueError(key + "必须为正整数")
        values[key] = str(int(values[key]))
    if values.get("MEM_FRACTION") and not 0 < float(values["MEM_FRACTION"]) < 1:
        raise ValueError("MEM_FRACTION必须在0与1之间")
    if not values["IMAGE"] or any(char.isspace() for char in values["IMAGE"]):
        raise ValueError("IMAGE为空或含空白")
    return values


def gpu_sysfs():
    root = Path("/sys/class/kfd/kfd/proc")
    if not root.is_dir() or not Path("/dev/kfd").is_char_device() or not Path("/dev/dri").is_dir():
        raise ValueError("缺少可核验的KFD驱动、设备或进程目录")
    return root


def gpu_free(selected):
    requested = set(selected.split(","))
    for context in gpu_sysfs().iterdir():
        # 不把无法映射卡组的KFD持有者当成空闲；不停止或驱逐任何他人进程。
        env = dict(item.split(b"=", 1) for item in (Path("/proc") / context.name / "environ").read_bytes().split(b"\0") if b"=" in item)
        declared = env.get(b"HIP_VISIBLE_DEVICES", b"").decode()
        if b"ROCR_VISIBLE_DEVICES" in env or not re.fullmatch(r"[0-9]+(?:,[0-9]+)*", declared):
            raise ValueError("无法证明KFD持有者卡组与所选GPU不相交：PID=" + context.name)
        if requested.intersection(str(int(value)) for value in declared.split(",")):
            raise ValueError("所选GPU已有KFD持有者：PID=" + context.name)


def owns_listener(host, port, proc=Path("/proc")):
    inodes = set()
    for row in (proc / "net/tcp").read_text().splitlines()[1:]:
        fields = row.split()
        address, bound_port = fields[1].split(":")
        bound_host = ".".join(str(byte) for byte in bytes.fromhex(address)[::-1])
        if fields[3] == "0A" and int(bound_port, 16) == int(port) and bound_host == host:
            inodes.add("socket:[" + fields[9] + "]")
    for process in proc.glob("[0-9]*"):
        for descriptor in (process / "fd").glob("*"):
            try:
                if os.readlink(descriptor) in inodes:
                    return True
            except FileNotFoundError:
                # 进程退出或连接关闭时fd会自然消失，不能把其它进程的fd当成本实例监听。
                continue
    return False


def emit(values):
    sys.stdout.write("\0".join(key + "=" + str(value) for key, value in values.items()) + "\0__OK__=1\0")


def main():
    action, *arguments = sys.argv[1:]
    if action == "normalize":
        emit(normalize(dict(item.split("=", 1) for item in arguments)))
        return 0
    if action in ("gpu-free", "gpu-sysfs"):
        gpu_free(arguments[0]) if action == "gpu-free" else gpu_sysfs()
        return 0
    manifest = json.loads((ROOT / "MANIFEST.json").read_text())
    if action == "verify-kit":
        rows = [{"path": row["path"], "size": (ROOT / row["path"]).stat().st_size,
                 "hash_kind": "sha256", "digest": row["sha256"]} for row in manifest["files"]]
        verify_files(ROOT, rows)
    elif action == "verify-model":
        model = json.loads((ROOT / "model-manifest.json").read_text())
        validate_model_manifest(model)
        verify_files(Path(arguments[0]), model["files"])
    elif action in ("owner", "recover", "identity", "same"):
        record = json.load(sys.stdin)[0]
        owned(record, manifest, arguments[0], arguments[1])
        if action == "recover":
            emit(recover(record, manifest, arguments[0], arguments[1]))
        elif action == "identity":
            config = recover(record, manifest, arguments[0], arguments[1])
            print("|".join((config["MODEL_DIR"], config["GPUS"], "docker", config["PORT"])))
        elif action == "same":
            config = recover(record, manifest, arguments[0], arguments[1])
            wanted = dict(item.split("=", 1) for item in arguments[2:])
            for key, value in wanted.items():
                if key == "IMAGE_REFERENCE" or (key == "SHM_SIZE" and not value):
                    continue
                if config.get(key) != value:
                    raise ValueError("与现有实例配置不同：" + key)
        else:
            emit({"CID": record["Id"], "RUNNING": "1" if record["State"]["Running"] else "0",
                  "LABELS": ",".join(key + "=" + record["Config"]["Labels"][key] for key in ("publisher", "pkg", "line", "launch_id", "port"))})
    elif action == "image":
        image = json.load(sys.stdin)[0]
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", image["Id"]):
            raise ValueError("镜像没有可核对的配置ID")
        if arguments[0] == manifest["image"] and arguments[0] not in image.get("RepoDigests", []):
            raise ValueError("镜像manifest坐标与实际镜像不符")
        print(image["Id"])
    elif action == "device":
        if os.environ.get("HSA_OVERRIDE_GFX_VERSION") or os.environ.get("ROCR_VISIBLE_DEVICES"):
            raise ValueError("拒绝架构伪装或叠加设备重映射")
        actual = version(manifest["engine"])
        if actual != manifest["engine_version"]:
            raise ValueError("实际引擎版本不符：" + actual)
        import torch
        print(json.dumps({"engine_version": actual, "devices": check_devices(torch.cuda)}, ensure_ascii=False))
    elif action == "attest":
        argv = Path("/proc/1/cmdline").read_bytes().decode().strip("\0").split("\0")
        if any("container.sh" in value for value in argv):
            return 20
        host, port = os.environ["HOST"], os.environ["PORT"]
        check_arguments(argv, manifest["engine"], host, port)
        if version(manifest["engine"]) != manifest["engine_version"]:
            raise ValueError("服务所在环境的引擎版本不符")
        if not owns_listener(host, port):
            return 20
        url = "http://" + ("127.0.0.1" if host == "0.0.0.0" else host) + ":" + port
        try:
            with urlopen(url + "/v1/models", timeout=min(5, int(os.environ["REQUEST_TIMEOUT"]))) as response:
                models = json.load(response)
        except URLError:
            return 20
        cards = [row for row in models.get("data", []) if row.get("id") == "Qwen4-35B-A3B"]
        if len(cards) != 1 or cards[0].get("max_model_len") != 1048576:
            raise ValueError("模型API未证明本次模型身份及原生1048576上下文")
        if arguments == ["smoke"]:
            request = Request(url + "/v1/chat/completions", data=json.dumps({
                "model": "Qwen4-35B-A3B", "messages": [{"role": "user", "content": "只回答一个字：好"}],
                "max_tokens": 16, "temperature": 0, "stream": False, "chat_template_kwargs": {"enable_thinking": False},
            }).encode(), headers={"Content-Type": "application/json"})
            with urlopen(request, timeout=int(os.environ["REQUEST_TIMEOUT"])) as response:
                result = json.load(response)
            if not result["choices"][0]["message"].get("content") or result["usage"]["completion_tokens"] <= 0:
                raise ValueError("真实短文本请求没有有效输出")
        print(json.dumps({"engine": manifest["engine"], "engine_version": manifest["engine_version"],
                          "model": cards[0]["id"], "context_length": cards[0]["max_model_len"],
                          "tp": 4, "dtype": "bfloat16", "vision": True, "host": host, "port": port,
                          "socket_owned": True, "short_request": "passed" if arguments == ["smoke"] else "not-repeated"}, ensure_ascii=False))
    else:
        raise ValueError("未知核验动作")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, IndexError, ImportError) as error:
        print("核验失败：" + str(error), file=sys.stderr)
        raise SystemExit(1)
