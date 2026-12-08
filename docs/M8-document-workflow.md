# 文档优先工作台改造

基线 main df941778e8d8e54214b7e04517056d2b89177856。分支 codex/document-chunk-workflow。沿用原 LightRAG 上传/解析、原有 F/R/V/P/S 和 H、原 review/assignment/extraction/fusion、TrustGraph 核心和 LightRAG 原模型队列。

## 使用流程

1. 上传默认仅解析及初始分块（skip_graph=true）；高级自动匹配上传作为旧流程保留。文档完成后进入本体工作台，选择本次授权 TTL（现有审核会话约束，需先有可用本体）。
2. 分块页可选择 F/R/V/P/S/H、Token 上限和重叠，应用后在左列表查看块，右边展示正文。新增块、修改块以只读全文鼠标拖选 Unicode 字符范围保存，删除块仅移出当前审核布局。保留原拆合及历史。重新分块替换当前布局、旧结果不参与导出；其他人工修改仅影响对应块。不能删除最后一个块；可增加新块再删除。
3. 选择并应用三种抽取策略：full（全授权本体，默认提示词，无向量匹配）、subset（按块匹配本体子集，可用原范围编辑器）、profile_default（按块匹配预设，未命中采用完整授权本体及默认提示词；可人工选预设或默认）。默认预设是会话中的完整范围+提示词，不另建预设实体。Embedding 错误不能当作无匹配。旧四模式 API/历史任务继续兼容。切换策略保留布局、清除旧有效决定，历史不删。
4. 抽取页在左列表点击各块抽取，也可勾选批量提交。full 的 pending 块直接生成完整范围；其他模式需先匹配或人工配置。选中的 draft 在提交时确认，无需等待整篇审核完成。每次 API 最多 8 块，UI 分批提交，后端原 extract-role queue 处理并发及等待。实际进度为已预留/已进入模型队列或执行中/成功/失败，不显示虚构百分比。服务重启导致的悬挂尝试需显式放弃后重试。最终完整导出仍要求当前布局每块成功或明确跳过。

## API

在现有认证 /ontology/reviews/{review_id} 下新增 GET /source、POST /source-range、POST /rechunk、PUT /strategy、POST /extract-queue (202)、GET /chunk-progress。source-range/rechunk 校验全文哈希与布局版本；策略修改使用 strategy_revision 和 layout_revision。抽取提交保存冻结决定 revision 与结果来源，防止旧结果恢复。原 /extract 保留同步行为。

全文来自 native full_docs，复用 strip_lightrag_doc_prefix。派生记录仍存原 review_chunk_derivations，仅存源标识与范围，不复制全文。parsed-document:ID 明确标识全文来源而非真实原始块 ID。原文本块及索引不改动。对原生 chunker 输出需验证 exact _source_span 或唯一连续原文匹配；遇非连续、改写或歧义，拒绝应用并保留旧布局。P 在可取得 blocks_path 时使用原 sidecar，否则原 P 自己退回 R。界面全文上限 200 万 Unicode 字符，每块 32000 字符及原生 embedding token 上限；重新分块最多 5000 块。真实原生 F/R/V/P/S/H 及复杂表格需联调，当前测试仅验证原接口 dispatch 和适配契约。

## 验证及基线问题

最新基线的 upstream/trustgraph 为普通 vendored tree，旧 CI 递归收集了上游全部测试；已改为 pytest tests 并在独立路径检出固定官方 TrustGraph 做生成源码检查。原 main 的 LightRAG gitlink 已变为 cfb52d20c4e703392b4674608bef8fe2bf6a3a51，GitHub connector 读取该提交返回 404，而现有应用补丁、构建脚本仍 pin 47f67ae9dd9c20542e4fb772cf8779b953c25c3a。没有擅自回退 gitlink；此问题阻止对最新 native 源的真实完整构建。UI 新补丁仍根据原 47f67ae9 和已有补丁链生成。适配层 CI 不等价于完整 TypeScript/Vite、浏览器和实际模型验收。

修正旧测试中的错误 fixture/doc_id、未定义 helper、无序并发断言，以及与已实现多继承、共享属性、等价类兼容和 URI 迁移不符的过时预期。不删除测试，不跳过失败。第一轮新增功能通过，旧回归 8 项失败；修正后 155 passed / 2 failed（两个旧版本迁移测试使用了不同命名空间，已改用相同 URI 的版本变更）。最终 CI 状态见 PR 检查。
