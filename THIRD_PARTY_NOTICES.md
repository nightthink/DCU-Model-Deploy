# 第三方声明

本仓库不再分发基础 Docker 镜像与模型权重（拉起时自动获取，或按各线 README 离线获取）。

- **SGLang**（Apache-2.0）：各配置线在 SourceFind SGLang 镜像上以运行时补丁形式运行，
  被修改/挂载覆盖的 SGLang 文件保留上游许可证。
- **DocPang/qwen38-k100ai-int8-optimization**（MIT）：09/11 线的 raw-q8 verifier 思路与
  v1.2.2 非贪婪修复三文件、chat 模板源自该项目；12 线直接运行其 v1.3.1 成品镜像
  （镜像获取方式与 SHA256 见 12 线 README）。特此致谢。
- **z-lab/dflash**（MIT）：DFlash2 草稿模型与算法上游。
- **vLLM**（Apache-2.0）：C 线（05-08）补丁的上游。
- **[codingmiao/qwen4-35ba3b-sglang-k100ai](https://github.com/codingmiao/qwen4-35ba3b-sglang-k100ai/blob/main/README.md)**：Qwen4的22线参考其海光SGLang移植、内核优化及部署验收成果，实测参考固定提交`3b166a9286a654a4ecf47323dbc625a5c8ad52c9`。本次仅发布本仓配置说明和测量资料，不重新分发或重新许可该项目的代码；第三方文件及其许可证、版权和NOTICE仍以原项目为准，不将其适配成果归为本仓自研。
- 海光/SourceFind 的 DTK、闭源算子库与基础镜像版权归其所有；本仓库仅含用户态配置与补丁，
  不含任何官方闭源组件的再分发。

Qwen4的21线使用厂商vLLM镜像，22线使用厂商SGLang镜像及上述参考适配成果；本次不包含这些镜像、第三方补丁或模型权重。模型与第三方组件的原许可不因本仓MIT许可而改变。
