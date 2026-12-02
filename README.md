# unstructToOnto

非结构化文档 → 原生分块 → 本体/预设候选 → 人工或显式免审 → 冻结配置抽取 → 证据与知识归并 → JSON/TTL/图谱。仅使用固定 LightRAG EDP 与官方 TrustGraph，不引入 GPTONTO。

**当前状态：主要单文档业务链路和界面补丁已实现，H 层次化事件分块已接入代码；完整原服务、实际前端、离线镜像及真实模型尚未验收。** 不将适配测试视为完整部署或抽取准确率。最新状态与测试见 [DELIVERY.md](DELIVERY.md)，系统审计及剩余事项见 [综合审计](docs/PLAN-AUDIT-M7.md)。

## 构建

```bash
git clone --recurse-submodules https://github.com/Wavelet010/unstructToOnto.git
cd unstructToOnto
git submodule update --init --recursive
```

LightRAG 位于 `upstream/lightrag-edp/fixed-pkg/lightrag`，固定提交 47f67ae9dd9c20542e4fb772cf8779b953c25c3a；TrustGraph 位于 `upstream/trustgraph`，固定提交 62dc5b9a62d55253205c8dffc9fdf2e3ca75d9b3。不要自行更新到分支最新版本。私有 LightRAG 子模块需要访问权限；默认公开仓库 CI token 不足以检出。

联网同架构 Linux 构建机（Docker Compose v2）：

```bash
bash scripts/build-offline.sh ../unstruct-offline
```

完整成功后复制整个输出目录，按 [离线部署说明](deploy/README-offline.md) 配置模型及启动。使用原 Dockerfile/Bun/uv/entrypoint/Compose；不包含私有数据及实际 .env。可选 Private native build validation 工作流需配置只读 token，仅输出成败、不公开私有源代码或构建产物。开发环境启动和真实 smoke 见 [M7 接入文档](docs/M7-integration.md)。

## 业务模块与历史实施说明

| 阶段 | 文档 |
|---|---|
| M1 原生文档和文本块 | [分块读取桥接](docs/M1-chunk-bridge.md) |
| M2 TTL 管理与本体匹配 | [本体索引](docs/M2-ontology.md) |
| M3 预设 | [抽取预设](docs/M3-profiles.md) |
| M4 双路匹配及冻结审核 | [审核契约](docs/M4-review.md) |
| M5 证据约束抽取 | [正式抽取及试抽取](docs/M5-extraction.md) |
| M6 单文档知识融合 | [融合与导出](docs/M6-fusion.md) |
| M7 原 UI/上传任务/图谱/离线 | [集成验收](docs/M7-integration.md) |
| 综合审计 | [方案核对、复用清单、后续工作](docs/PLAN-AUDIT-M7.md) |

H 选项 `hierarchical_event` 复用原 S 标题解析、原 R 递归分块和原 token guard；不会替换 F/R/V/P/S。事件指检测到的标题区间，不是语义事件识别。保留前导摘要、标题位置和精确解析文档偏移。旧文本块若无可信映射，仅提供块内证据。strict 预设只允许缩小范围，expand 允许授权范围内扩展；重置使旧有效抽取失效，保留历史。人工分块修订已接入，支持拆分、相邻合并、调整边界、保留原文切片映射及局部失效；任意改写原文不属于本功能。见 [人工分块](docs/M7-manual-chunks.md)。

示例：[TTL](examples/device.ttl)、[抽取预设](examples/inspection-profile.json)。继续开发先读 [AGENTS.md](AGENTS.md) 和 [DELIVERY.md](DELIVERY.md)；避免重新实现原有能力，不允许以占位或模拟结果冒充真实验收。第三方代码见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
