# 22线：参考SGLang · BW100四卡 · Qwen4-35B-A3B

本页记录已完成实测的配置，原测量路由为21B。22线参考[codingmiao/qwen4-35ba3b-sglang-k100ai的README](https://github.com/codingmiao/qwen4-35ba3b-sglang-k100ai/blob/main/README.md)，固定参考提交`3b166a9286a654a4ecf47323dbc625a5c8ad52c9`。感谢其移植、内核优化和部署验收成果，不将这些第三方适配归为本仓自研。

## 固定来源和实际配置

| 项目 | 本次实测值 |
|---|---|
| 模型 | 完整`Qwen/Qwen4-35B-A3B`，revision `c93e56b88723044caa5fb44d752795e41f7a0cc8` |
| GPU／精度 | BW100／gfx936 ×4，BF16，TP4，视觉开启 |
| 厂商SGLang版本 | `0.5.18+dtk2604.torch2110.2609201917.g2b8d2b` |
| 镜像坐标 | `harbor.sourcefind.cn:5443/hcu/admin/base/custom@sha256:35925278f0cbe5e21c9c1bf94d8b39f9272fb5a7d71e985a21d5072fe3e2ed49` |
| 镜像config摘要 | `sha256:0afabcb5a62e8558950edf36da5964a7b694199e183297af0e72af7ddff71d97`，与上行manifest坐标不同 |
| 资源限制 | 32CPU、220GiB内存、8192PID |
| 隔离 | host网络、host IPC、privileged；模型只读；容器`--init=false` |
| 正式启动入口 | 固定参考移植包的`dcu/start_qwen4.sh`，不是本仓新建的起服路径 |
| 环境 | `DTYPE=bfloat16`、`TP=4`、`CONTEXT_LENGTH=1048576`、`MEM_FRACTION=0.78`、`Q4_LM_ONLY=0` |
| 额外正式参数 | `EXTRA_ARGS=--host 127.0.0.1 --default-chat-template-kwargs {"enable_thinking":false}` |

以上是本次现场选择，不是其它部署的通用默认值。新环境仍须按照固定参考准备镜像、模型、移植包，并执行其正式核对、应用和preflight；仅复制参数不能代替这些步骤。本次实测的40个生产补丁文件与固定参考一致，只修正了HC自检的比较对象，没有放宽阈值。本仓不再分发该参考代码或镜像。

上游README的记录条件为K100-AI／gfx928、256K上下文；本仓记录的是BW100／gfx936、原生1048576。gfx928专用预检在gfx936上的跳过单列，不记为通过。原实测容器使用host／privileged隔离，本页不把它当成生产隔离推荐；服务仅监听`127.0.0.1:30400`，没有新增公网端口或UFW开放需求。

## 功能与性能绑定

- 首轮通过256K参考基线、原生1M、文本及红蓝两图；真实重启后复验1M配置和三条短请求，**没有重发1M长请求**。MTP未启用。
- 合格标准测量：2026-12-13，原记录名`standard-perf-03`，两个完整周期、107条采样，默认非思考模式，与21线模式对齐。
- [完整性能报告](../../bench/21-22-qwen4-bw100-20261213/22/report.md)、[107条原始采样](../../bench/21-22-qwen4-bw100-20261213/22/rounds.jsonl)、[来源与SHA256](../../bench/21-22-qwen4-bw100-20261213/source-map.json)。这些数据只绑定本线。
- 输出500–900 token时：输入45–80K档TTFT中位0.41秒、decode 80.9 tok/s（n=13）；输入320–350K档2.74秒、72.9 tok/s（n=7）。其余输出档及冷前缀成本见原报告。
- 此前`standard-perf-02`最低命中81.1%，原量具判定失败，不纳入本次有效矩阵；对齐非思考模式后通过是本次观察，不扩大为所有缓存偏差根因已证明。

两张纯色图不证明全部多模态能力；两周期标准负载不证明更高并发、长期稳定性或生产SLO。与21线的资源、软件栈和隔离方式不同，不作等资源上限比较。本次仅公开配置说明和测量资料，未发布新拉起包、未重新现场验收，也未通过A3最终保障门。

返回[Qwen4总览](../README.md)；许可及第三方归属见[仓库声明](../../THIRD_PARTY_NOTICES.md)。
