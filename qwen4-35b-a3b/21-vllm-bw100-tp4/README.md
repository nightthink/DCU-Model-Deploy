# 21线：厂商vLLM · BW100四卡 · Qwen4-35B-A3B

本目录提供21线厂商vLLM的候选拉起包源码，是Qwen4的可选路线；**Qwen4首选[22线参考SGLang](../22-sglang-bw100-tp4/)**。构建与使用见[Qwen4总览](../README.md)。本页下方另行记录历史实测配置，原测量路由为21A，不意味着其它主机、镜像或新包已经通过同样验收。

独立拉起包源码和本地验证要求另见[部署合同](../docs/deployment-contract.md)：新包默认目标为宿主机`0.0.0.0`监听，尚未完成GPU现场验收；下表保留原`network=none`实测条件，不把新代码或替身测试写成历史实测。

## 固定来源和实际配置

| 项目 | 本次实测值 |
|---|---|
| 模型 | 完整`Qwen/Qwen4-35B-A3B`，revision `c93e56b88723044caa5fb44d752795e41f7a0cc8` |
| GPU／精度 | BW100／gfx936 ×4，BF16，TP4，视觉开启 |
| 厂商vLLM版本 | `0.33.0+dtk2610.torch2130.2612042108.g6d95a5` |
| 固定镜像 | `harbor.sourcefind.cn:5443/hcu/admin/base/custom@sha256:105f64ba3609ba3638ec7d45d97c95f6a84fdb2b117baf9ca9ee62f076745b9f` |
| 资源限制 | 8CPU、128GiB内存、512PID |
| 隔离 | 只读根和模型、network=none、无宿主端口发布、cap-drop=ALL、no-new-privileges |
| 模型参数 | `--served-model-name Qwen4-35B-A3B --tokenizer-mode qwen4 --tensor-parallel-size 4 --dtype bfloat16 --max-model-len 1048576 --trust-remote-code` |
| 默认对话模式 | `--default-chat-template-kwargs '{"enable_thinking":false}'` |
| PLE配置 | `--engram-config '{"cpu_offload":false}'` |
| 环境 | `OPENBLAS_NUM_THREADS=1`、`OMP_NUM_THREADS=1`、`HCU_QWEN4_QSA_PREDECODED=0` |

以上路径无关的参数是已测记录，不是其它部署的通用默认值。模型须按固定revision预先准备并只读挂载，镜像内须已有对应厂商环境；本仓不下载或再分发这些资产。未设置`HSA_OVERRIDE_GFX_VERSION`，不伪装架构。PLE使用GPU常驻，并关闭要求不同硬件规格的预解码QSA分支。

实测只在network=none容器内访问8000端口，没有公网监听或新增UFW开放需求；不要把本页参数直接当成宿主机对外服务命令。不同监听或隔离方案不在本次验证内。

## 功能与性能绑定

- 首轮与真实停止／启动后的复验，均通过文本、红蓝两图和真实1M请求。
- 合格标准测量：2026-12-13，原记录名`standard-perf-02`，两个完整周期、107条采样，默认非思考模式。
- [完整性能报告](../../bench/21-22-qwen4-bw100-20261213/21/report.md)、[107条原始采样](../../bench/21-22-qwen4-bw100-20261213/21/rounds.jsonl)、[来源与SHA256](../../bench/21-22-qwen4-bw100-20261213/source-map.json)。这三者共同绑定本线，不从22线移用数据。
- 输出500–900 token时：输入45–80K档TTFT中位1.73秒、decode 59.3 tok/s（n=13）；输入320–350K档9.29秒、57.8 tok/s（n=7）。其余输出档及冷前缀成本见原报告。

两张纯色图不证明全部多模态能力；两周期标准负载不证明更高并发、长期稳定性或生产SLO。与22线的资源、软件栈和隔离方式不同，不作等资源上限比较。当前已提供候选包构建源码并通过本地回归，尚无新包Release附件、未完成新包GPU现场验收，也未通过A3最终保障门。

返回[Qwen4总览](../README.md)；许可及第三方归属见[仓库声明](../../THIRD_PARTY_NOTICES.md)。
