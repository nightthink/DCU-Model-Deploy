# 第三方声明

本仓库不再分发基础Docker镜像与模型权重，获取方式以各线README为准；Qwen4候选包要求预先准备，不自动拉取。

- **SGLang**（Apache-2.0）：各配置线在 SourceFind SGLang 镜像上以运行时补丁形式运行，
  被修改/挂载覆盖的 SGLang 文件保留上游许可证。
- **DocPang/qwen38-k100ai-int8-optimization**（MIT）：09/11 线的 raw-q8 verifier 思路与
  v1.2.2 非贪婪修复三文件、chat 模板源自该项目；12 线直接运行其 v1.3.1 成品镜像
  （镜像获取方式与 SHA256 见 12 线 README）。特此致谢。
- **z-lab/dflash**（MIT）：DFlash2 草稿模型与算法上游。
- **vLLM**（Apache-2.0）：C 线（05-08）补丁的上游。
- **[codingmiao/qwen4-35ba3b-sglang-k100ai](https://github.com/codingmiao/qwen4-35ba3b-sglang-k100ai/blob/main/README.md)**（Apache-2.0）：Qwen4的22线参考其海光SGLang移植、内核优化及部署验收成果，固定提交`3b166a9286a654a4ecf47323dbc625a5c8ad52c9`，包含SGLang PR `#55182`成果。候选拉起包源码在[`qwen4-35b-a3b/third_party/`](qwen4-35b-a3b/third_party/)收集固定参考文件，保留[Apache许可全文](qwen4-35b-a3b/third_party/APACHE-2.0.txt)、[原NOTICE](qwen4-35b-a3b/third_party/NOTICE.md)及[逐文件来源清单](qwen4-35b-a3b/third_party/reference-lock.json)。本仓两项适配在[可读补丁](qwen4-35b-a3b/patches/bw100-adaptations.patch)披露：HC自检比较对象修正、绑定地址与前台入口支持；40个生产移植文件保持原样，不将第三方代码改为MIT或归为本仓自研。构建22线包时另生成`ADAPTATIONS.json`记录原／新文件摘要。
- 海光/SourceFind 的 DTK、闭源算子库与基础镜像版权归其所有；本仓库仅含用户态配置与补丁，
  不含任何官方闭源组件的再分发。

Qwen4的21线使用厂商vLLM镜像，22线使用厂商SGLang镜像及上述随源码提供的参考适配成果；基础镜像和模型权重不在仓库或拉起包内，须由使用者自行合法准备。模型与第三方组件的原许可不因本仓MIT许可而改变。候选源码公开和本地测试通过不等于新包已完成真实GPU现场验收。
