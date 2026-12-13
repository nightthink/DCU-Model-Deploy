#!/usr/bin/env python3
"""维护者固定资产准备和独立包构建；构建及现场启动不隐式下载。"""

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
REFERENCE_REPO = "codingmiao/qwen4-35ba3b-sglang-k100ai"
REFERENCE_COMMIT = "3b166a9286a654a4ecf47323dbc625a5c8ad52c9"
MODEL_REPO = "Qwen/Qwen4-35B-A3B"
MODEL_REVISION = "c93e56b88723044caa5fb44d752795e41f7a0cc8"


def fetch(url):
    request = Request(url, headers={"User-Agent": "DCU-Model-Deploy/source-preparation"})
    with urlopen(request, timeout=20) as response:
        return response.read()


def encode_json(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def git_blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def validate_model_manifest(model):
    spec = importlib.util.spec_from_file_location("qwen4_runtime_validation", ROOT / "scripts/runtime.py")
    runtime = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runtime)
    runtime.validate_model_manifest(model)


def model_manifest(metadata):
    if metadata.get("id") != MODEL_REPO or metadata.get("sha") != MODEL_REVISION:
        raise ValueError("模型身份或revision不符")
    entries = []
    for row in metadata["siblings"]:
        name = row["rfilename"]
        # 当前正式入口使用原生tokenizer；不把兼容tokenizer或说明文档变成运行前提。
        if "/" in name or name.startswith((".", "README")) or name == "LICENSE":
            continue
        lfs = row.get("lfs")
        entries.append({"path": name, "size": row["size"],
                        "hash_kind": "sha256" if lfs else "git-blob-sha1",
                        "digest": lfs["sha256"] if lfs else row["blobId"]})
    names = {row["path"] for row in entries}
    shards = {f"model-{index:05d}-of-00033.safetensors" for index in range(1, 34)}
    required = {"config.json", "model.safetensors.index.json", "tokenizer_config.json",
                "encoding_qwen4.py", "processing_qwen4.py", "preprocessor_config.json", "tiktoken.model"}
    if not shards.issubset(names) or len([name for name in names if name.endswith(".safetensors")]) != 33:
        raise ValueError("模型清单不是完整33分片")
    if not required.issubset(names):
        raise ValueError("模型清单缺少配置、原生tokenizer或视觉文件")
    return {"schema_version": 1, "repository": MODEL_REPO, "revision": MODEL_REVISION,
            "weight_shards": 33, "files": sorted(entries, key=lambda row: row["path"])}


def prepare_model():
    destination = ROOT / "model-manifest.json"
    if destination.exists():
        raise ValueError("模型清单已存在，拒绝覆盖；更新固定来源须单独审查")
    url = f"https://huggingface.co/api/models/{MODEL_REPO}/revision/{MODEL_REVISION}?blobs=true"
    result = model_manifest(json.loads(fetch(url)))
    destination.write_bytes(encode_json(result))
    print(f"已生成固定模型清单：{len(result['files'])}个运行文件，33个权重分片；未下载权重")


def prepare_reference():
    destination = ROOT / "third_party"
    if destination.exists():
        raise ValueError("第三方目录已存在，拒绝覆盖；请先核对已有锁定清单")
    api = f"https://api.github.com/repos/{REFERENCE_REPO}"
    tree = json.loads(fetch(f"{api}/git/trees/{REFERENCE_COMMIT}?recursive=1"))
    if tree.get("truncated"):
        raise ValueError("上游目录清单不完整")
    records = {row["path"]: row for row in tree["tree"] if row["type"] == "blob"}
    archive = fetch(f"{api}/tarball/{REFERENCE_COMMIT}")
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as bundle:
        prefix = bundle.getmembers()[0].name.split("/")[0]

        def source(path):
            member = bundle.getmember(prefix + "/" + path)
            if not member.isfile():
                raise ValueError("固定来源不是普通文件：" + path)
            data = bundle.extractfile(member).read()
            if git_blob(data) != records[path]["sha"] or len(data) != records[path]["size"]:
                raise ValueError("Git对象或长度不符：" + path)
            return data

        port_source = source("qwen4-port/port.py").decode()
        tests = {"qwen4-port/tests/" + name for name in
                 re.findall(r'os\.path\.join\(TESTS_DIR,\s*"([^"]+)"', port_source)}
        wanted = {"NOTICE.md", "qwen4-port/README.md", "qwen4-port/port.py", "qwen4-port/dcu/start_qwen4.sh"} | tests
        for name in records:
            if name.startswith(("qwen4-port/base/", "qwen4-port/files/", "qwen4-port/tests/configs/",
                                "qwen4-port/tests/function_call/", "qwen4-port/tests/parser/",
                                "qwen4-port/dcu/moe_configs/configs/")):
                wanted.add(name)
        if len([name for name in wanted if name.startswith("qwen4-port/files/")]) != 40:
            raise ValueError("上游生产移植文件数量不符")
        if len([name for name in wanted if name.startswith("qwen4-port/base/")]) != 33:
            raise ValueError("上游基线文件数量不符")
        license_url = "https://www.apache.org/licenses/LICENSE-2.0.txt"
        license_text = fetch(license_url)
        if b"Version 2.0, January 2004" not in license_text:
            raise ValueError("Apache许可证正文不符")
        with tempfile.TemporaryDirectory(prefix=".qwen4-reference-", dir=ROOT) as temporary:
            staged = Path(temporary) / "third_party"
            staged.mkdir()
            files = []
            for name in sorted(wanted):
                data = source(name)
                target = staged / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                files.append({"path": name, "git_blob": records[name]["sha"],
                              "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
            (staged / "APACHE-2.0.txt").write_bytes(license_text)
            lock = {"schema_version": 1, "repository": REFERENCE_REPO, "commit": REFERENCE_COMMIT,
                    "files": files, "license": {"path": "APACHE-2.0.txt", "url": license_url,
                    "sha256": hashlib.sha256(license_text).hexdigest()}}
            (staged / "reference-lock.json").write_bytes(encode_json(lock))
            staged.rename(destination)
    print(f"已准备固定参考：{len(files)}个原文件、40个生产文件、33个基线；未应用补丁或执行上游代码")


def git_value(*arguments):
    return subprocess.check_output(
        ["git", "-C", str(ROOT), *arguments], text=True, timeout=10,
    ).strip()


def package_readme(line, metadata):
    return f"""# q4-kit-{line}：Qwen4-35B-A3B独立拉起包

**当前仅本地验证，尚未通过新包GPU现场验收或A3最终保障门。**

## 使用前

- 需要Linux、Bash 4.4+、Python 3.8+、GNU timeout/coreutils、flock、setsid、nohup及ss；当前账户必须能访问Docker，包不自动sudo或安装依赖。
- 显式选定四张实际gfx936设备；需要/dev/kfd、/dev/dri及可核对的KFD进程目录。无法映射卡组或无权读取的KFD持有者按未知占用拒绝，不驱逐他人进程。
- 自行合法准备完整模型：Qwen/Qwen4-35B-A3B@{MODEL_REVISION}。启动按model-manifest.json核对46个运行文件及33分片内容，不下载权重。
- 本线镜像manifest坐标：`{metadata['image']}`。镜像必须已在本机，启动不pull；manifest与镜像配置ID分列记录，不互相替换。
- 默认HOST=0.0.0.0；没有内置鉴权或TLS，启动前确认允许来源、防火墙及各宿主IPv4入口。规则模板见部署合同，启动器不修改防火墙。

## 操作

以下MODEL_DIR仅为占位，须替换为已准备的实际目录；GPUS必须明确指定，不自动选卡。

```bash
MODEL_DIR=/path/to/Qwen4-35B-A3B GPUS=0,1,2,3 bash up.sh
bash up.sh state
bash up.sh logs
bash up.sh restart
bash up.sh stop
```

启动返回20仅表示派发，state返回0才表示基础就绪；stop成功返回51。
本线默认端口{metadata['port']}，默认绑定0.0.0.0。支持`bash up.sh start MODEL_DIR=... GPUS=... HOST=... PORT=...`；自定义端口后，查询、日志、停止和重启都带同一个`PORT=...`。
logs默认最多读取Worker及容器日志各80行；`bash up.sh logs -f`显式跟随，受COMMAND_TIMEOUT约束，到期返回124，不无限占用终端。

restart先从标签与快照互证的原容器读取模型挂载、镜像配置ID、环境及有效资源值，再停止和重建；当前shell里不同的模型、GPU、HOST或资源设置不会改写原配置。
stop等待退出并检查本实例KFD句柄，保留已停止容器及其配置；重建前才核对并移除旧容器。未建成容器、配置缺失或归属不明则拒绝恢复，不猜默认值。

## 配置与时限

本线初始资源为CPUS={metadata['cpus']}、MEMORY={metadata['memory']}、PIDS={metadata['pids']}；可显式覆盖正数限制，实际值从Docker原生配置读回。SHM_SIZE不提供时沿用Docker的实际默认，重启保留读回值。资源／镜像变更属于其它配置，不继承历史测量或默认配置的验收。

| 配置 | 默认秒数与作用 |
|---|---|
| COMMAND_TIMEOUT | 30，普通Docker调用；exec另包含REQUEST_TIMEOUT余量 |
| MODEL_TIMEOUT | 1800，完整模型与包的核验调用 |
| START_TIMEOUT | 7200，容器启动后的就绪等待 |
| PREPARE_TIMEOUT | 3600，22线完整apply/preflight阶段 |
| REQUEST_TIMEOUT | 60，单次真实短文本请求 |
| STOP_TIMEOUT | 300，容器退出和KFD归还各自的等待上限，不是整条stop耗时承诺 |

以上均可在启动时显式配置并随容器保存，只是有界运行配置，未证明在目标机器上一定足够。Worker总链另受MODEL_TIMEOUT+START_TIMEOUT+5×COMMAND_TIMEOUT限制，超时保留失败阶段、容器和日志；不自动重试或清理他人资源。
21线保留只读根／模型、cap-drop=ALL和no-new-privileges；可写缓存仅在容器/tmp（tmpfs）内。22线沿用host IPC、privileged和init=false，适配仅写本容器层及/tmp，包和模型挂载只读，不是生产隔离推荐。

## 核对与故障处理

- VERSION包含源码HEAD和所选内容摘要；MANIFEST.json列出来源及实际入包SHA。同HEAD修改文件会得到不同包身份；清单核验不等于来源签名。
- 构建包不含权重、镜像、凭据、state或logs。现场生成的state/logs是本实例证据，不作为公开发布材料。
- state报告快照原因、Worker阶段、原生容器配置和归属；READY还要求实际进程参数、引擎版本、本实例IPv4监听、模型API的1048576上限及一条真实短请求。API未提供必要证明时失败，不把HTTP200写成1M通过。
- 模型缺文件／摘要不符：按固定revision补齐后重新启动；错引擎、未知移植基线、GPU／端口占用：先看日志并解决对应条件，不用force、架构伪装或跳过检查继续。
- 22线完整参考自检逐项记录passed/skipped/failed；gfx928专用跳过不记通过，HC必须实际通过。原始NOTICE和Apache许可见third_party/，两项修改见ADAPTATIONS.json和patches/。
- 启动失败、资源未归还或归属冲突时，包不宣称已回收；不要手工删除快照后按名称强清其它资源。没有容器时无法从容器恢复配置，应修正条件后显式start。

本地替身只证明代码边界，不证明真实引擎、图片、1M、宿主非loopback入口或远端来源规则；新包仍须另获现场授权逐项验收。完整合同见[部署合同](docs/deployment-contract.md)。
"""


def stage_reference(root):
    source = ROOT / "third_party"
    lock = json.loads((source / "reference-lock.json").read_text())
    if lock["repository"] != REFERENCE_REPO or lock["commit"] != REFERENCE_COMMIT:
        raise ValueError("参考源码身份不符")
    expected = {row["path"] for row in lock["files"]} | {"reference-lock.json", lock["license"]["path"]}
    actual = {path.relative_to(source).as_posix() for path in source.rglob("*") if path.is_file()}
    if expected != actual:
        raise ValueError("固定参考存在缺失或未列入清单的文件")
    for row in lock["files"]:
        if hashlib.sha256((source / row["path"]).read_bytes()).hexdigest() != row["sha256"]:
            raise ValueError("固定参考摘要不符：" + row["path"])
    if hashlib.sha256((source / lock["license"]["path"]).read_bytes()).hexdigest() != lock["license"]["sha256"]:
        raise ValueError("第三方许可证摘要不符")
    shutil.copytree(source, root / "third_party")
    patch = ROOT / "patches/bw100-adaptations.patch"
    (root / "patches").mkdir()
    shutil.copyfile(patch, root / "patches" / patch.name)
    command = ["git", "apply", "--directory=third_party"]
    subprocess.run([*command, "--check", str(patch)], cwd=root, check=True, timeout=10)
    subprocess.run([*command, str(patch)], cwd=root, check=True, timeout=10)
    changed = []
    for row in lock["files"]:
        digest = hashlib.sha256((root / "third_party" / row["path"]).read_bytes()).hexdigest()
        if digest != row["sha256"]:
            changed.append({"path": row["path"], "original_sha256": row["sha256"], "adapted_sha256": digest})
    if {row["path"] for row in changed} != {"qwen4-port/tests/hc_norm_gate_test.py", "qwen4-port/dcu/start_qwen4.sh"}:
        raise ValueError("适配改动超出HC自检和前台入口")
    (root / "ADAPTATIONS.json").write_bytes(encode_json({
        "reference_commit": REFERENCE_COMMIT, "production_files_unchanged": True,
        "patch": "patches/" + patch.name, "patch_sha256": hashlib.sha256(patch.read_bytes()).hexdigest(), "files": changed,
    }))
    (root / "THIRD_PARTY_NOTICES.md").write_text(
        "# 第三方归属\n\n本仓启动／构建代码及共享模块沿用根目录MIT许可。\n\n"
        f"22线移植来自{REFERENCE_REPO}@{REFERENCE_COMMIT}，包含SGLang PR #55182成果；不归为本仓自研。\n\n"
        "Apache-2.0全文见third_party/APACHE-2.0.txt，原NOTICE见third_party/NOTICE.md。"
        "本仓仅按ADAPTATIONS.json及patches/披露的diff修改HC自检和前台入口；40个生产文件保持原样。\n\n"
        "镜像和模型不在包内，其原许可不变，须由使用者自行合法获取。\n"
    )


def build_one(line, output):
    candidates = sorted(path for path in ROOT.glob(line + "-*") if path.is_dir())
    if len(candidates) != 1:
        raise ValueError("线路目录缺失或不唯一：" + line)
    configuration = candidates[0]
    metadata = dict(re.findall(r"^# @([a-z]+) (.+)$", (configuration / "serve.sh").read_text(), re.M))
    model = json.loads((ROOT / "model-manifest.json").read_text())
    validate_model_manifest(model)
    commit = os.environ.get("SOURCE_COMMIT") or git_value("rev-parse", "HEAD")
    epoch = int(os.environ.get("SOURCE_EPOCH") or git_value("log", "-1", "--format=%ct"))
    repository = os.environ.get("SOURCE_REPO", "DCU-Model-Deploy")
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise ValueError("SOURCE_COMMIT须为真实完整Git提交")
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="qwen4-build-") as temporary:
        root = Path(temporary) / ("q4-kit-" + line)
        root.mkdir()
        (root / ".primary").write_text(configuration.name + "\n")
        (root / "README.md").write_text(package_readme(line, metadata))
        for source in sorted((ROOT / "scripts").iterdir()):
            if source.is_file() and source.suffix in (".sh", ".py"):
                if line == "21" and source.name == "preflight.py":
                    continue
                shutil.copyfile(source, root / source.name)
        for name in ("serve.sh", "README.md"):
            target = root / configuration.name / name
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(configuration / name, target)
        for name in ("LICENSE",):
            shutil.copyfile(ROOT.parent / name, root / name)
        shutil.copyfile(ROOT / "model-manifest.json", root / "model-manifest.json")
        shared = []
        for relative in ("common/contract.sh", "common/lifecycle.sh", "lib/carrier.sh", "lib/stages.sh"):
            source = ROOT.parent / "qwen3.8-27b/scripts" / relative
            target = root / relative
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(source, target)
            shared.append({"path": "qwen3.8-27b/scripts/" + relative,
                           "sha256": hashlib.sha256(source.read_bytes()).hexdigest()})
        (root / "docs").mkdir()
        contract = (ROOT / "docs/deployment-contract.md").read_text()
        # 包内保留运行说明；设计中的仓库来源链接转换为固定提交，避免依赖源码树位置。
        def source_link(match, origin=ROOT / "docs"):
            label, href = match.groups()
            if href.startswith(("https://", "http://", "#")):
                return match.group(0)
            target = (origin / href).resolve()
            if origin == configuration and target == ROOT / "docs/deployment-contract.md":
                return match.group(0)
            path = target.relative_to(ROOT.parent).as_posix()
            return f"[{label}](https://github.com/nightthink/DCU-Model-Deploy/blob/{commit}/{path})"
        (root / "docs/deployment-contract.md").write_text(re.sub(r"\[([^\]]+)\]\(([^)]+)\)", source_link, contract))
        (root / configuration.name / "README.md").write_text(re.sub(
            r"\[([^\]]+)\]\(([^)]+)\)", lambda match: source_link(match, configuration),
            (configuration / "README.md").read_text(),
        ))
        if line == "22":
            stage_reference(root)
        files = sorted(path for path in root.rglob("*") if path.is_file())
        content = "".join(f"{path.relative_to(root).as_posix()}:{hashlib.sha256(path.read_bytes()).hexdigest()}\n" for path in files)
        digest = hashlib.sha256(content.encode()).hexdigest()[:12]
        version = datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y%m%d") + f"-g{commit[:7]}-d{digest}"
        (root / "VERSION").write_text(f"q4-kit-{line} {version}\n")
        manifest = {
            "schema_version": 1, "kit": {"id": "q4-kit-" + line, "line": line, "version": version},
            "source": {"repo": repository, "commit": commit}, "shared_sources": shared,
            "config_dir": configuration.name, "engine": metadata["engine"],
            "engine_version": metadata["version"], "image": metadata["image"],
            "served_model": "Qwen4-35B-A3B", "context_length": 1048576,
            "defaults": {"HOST": "0.0.0.0", "PORT": int(metadata["port"])},
            "entrypoints": {"orchestrated": "up.sh"},
            "files": [{"path": path.relative_to(root).as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                      for path in sorted(root.rglob("*")) if path.is_file()],
        }
        (root / "MANIFEST.json").write_bytes(encode_json(manifest))
        destination = output / f"q4-kit-{line}-{version}.tar.gz"
        with destination.open("xb") as raw:
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
                with tarfile.open(mode="w", fileobj=compressed, format=tarfile.PAX_FORMAT) as bundle:
                    for path in sorted(root.rglob("*")):
                        archive_path = root.name + "/" + path.relative_to(root).as_posix()
                        info = bundle.gettarinfo(str(path), archive_path)
                        info.uid = info.gid = 0
                        info.uname = info.gname = ""
                        info.mtime = epoch
                        info.mode = 0o755 if path.is_dir() or path.suffix == ".sh" else 0o644
                        info.pax_headers = {}
                        if path.is_file():
                            with path.open("rb") as source:
                                bundle.addfile(info, source)
                        else:
                            bundle.addfile(info)
        print(f"已构建{destination.name}；SHA256={hashlib.sha256(destination.read_bytes()).hexdigest()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("asset", choices=("model", "reference", "build"))
    parser.add_argument("line", nargs="?")
    parser.add_argument("output", nargs="?")
    arguments = parser.parse_args()
    if arguments.asset == "build" and arguments.line not in ("21", "22", "all"):
        parser.error("构建仅支持21、22或all")
    try:
        if arguments.asset == "build":
            for line in (("21", "22") if arguments.line == "all" else (arguments.line,)):
                build_one(line, Path(arguments.output or ".").resolve())
        else:
            (prepare_model if arguments.asset == "model" else prepare_reference)()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, tarfile.TarError) as error:
        print("资产准备失败：" + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
