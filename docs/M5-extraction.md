# M5 本体约束正式抽取（后端）

## 复用与必要改造
固定 TrustGraph 的 Processor.build_extraction_variables、PromptManager.parse_jsonl、simplified_parser.py、entity_normalizer.py 原样复用（同步脚本检查）。原 extractor 的 transport、选本体、异常吞掉返回 []、RDF 投影不适合 M4 冻结范围与事实证据，不能直接调用其 do_extract。部署配置中的 extract-with-ontologies 完整模板正文未在固定源码找到；本地 prompts/extraction_system.txt 为原混合 JSONL 契约的最小证据扩展，不宣称是原模板。TripleConverter 继承约束已在 M3 复用，原转换器把属性变成字符串、可能按规范化名称合并实体、丢证据，因此本轮保存类型化实例和事实，M6 再转换 RDF/PROV-O。不引入消息队列或新 LLM 调度。

调用 LightRAG role_llm_funcs["extract"] 已包装函数（原 operate.py 使用相同角色）；使用当前角色模型配置，不读未包装 llm_model_func。不重新匹配、不调用 Embedding。不缓存非法模型输出；结果复用按冻结决策、实际 prompt hash、模型名称/绑定和契约版本，force=true 显式重跑（provider 自身缓存行为仍由配置决定）。

## 输入与输出
只使用审核确认的 selected_schema/selections、ancestor_context、业务/排除指令及兼容示例。正例最多2、负例最多1（无负例时正例最多3）；已有预设 example_hits 优先，否则按 ID 稳定选择。不引入新模型检索。MAX_EXTRACT_INPUT_TOKENS 默认20480（原 LightRAG 配置），用现有 tokenizer 检查；预算不足省略示例并记录，不截断范围或文本；源字符上限32000。原 content 是解析后的 chunk，标题只作上下文；生成的独立 image/table/equation 描述块不当作原文证据。

JSONL 三种原事实类型，加 ontology_id、局部实例 ID、端点 ID、evidence、可选 unit、最终 end 标记。原 JSONL parser 的容错由严格行数检查补足，缺尾标记、坏行、未知字段、未知 URI/端点、类型/方向错误、证据不存在均整个块失败，不提交部分事实。明确 {"type":"end"} 是合法空抽取。使用 M3 同一校验器，属性保持 JSON 原类型；证据保留原文 quote、全部精确匹配的半开区间 spans、ambiguous；Unicode codepoint offset 基于持久化解析 chunk content，不冒充 PDF 页码或源文件字节位置。原 LightRAG sidecar/heading/文件/块序号保存于 attempt.source。证据存在不证明语义蕴含或数值推导正确。跨块归并与页码/原文件级映射待 M6/M7。

## API（/ontology 前缀，原认证）
| 方法 | 路径 | 用途 |
|---|---|---|
| POST | /profiles/{id}/trial | text、可选 version、preview_only；隔离试抽取，不存正式事实 |
| GET | /reviews/{id}/chunks/{chunk_id}/prompt | 实际系统/用户提示、hash、示例 ID、预算、审核 revision |
| GET | /reviews/{id}/extraction-status | 整文档已确认/跳过/未审核数 |
| POST | /reviews/{id}/extract | chunks=[{chunk_id,expected_revision}]，最多8块；force 可重试成功 |
| GET | /reviews/{id}/extractions?offset=0&limit=20 | 仅当前决定对应的最新成功/跳过（分页） |
| GET | /reviews/{id}/chunks/{chunk_id}/extraction-history | 历史尝试，含失败 |
| GET | /reviews/{id}/attempts/{attempt_id} | 单次详情 |
| POST | /reviews/{id}/attempts/{attempt_id}/abandon | 放弃残留 running（不强制取消 provider） |

正式抽取前所有文档块必须 confirmed/skipped，再提交任意最多8块。每块运行状态独立，源 fingerprint、审核 revision、有效 ontology scope 前后检查、SQLite CAS 防止过期写入。模型失败或非法响应记录 failed，来源/配置变化 stale，跳过不调用模型。返回数组中逐条检查 state，HTTP 200 不表示每块成功。旧成功结果仍保留；只有当前决定对应的最新成功结果可用于 M6。force 失败不破坏旧成功记录。锁/解锁不改变语义决定 key，但运行中 revision 变化仍阻止提交。崩溃遗留 running 需明确 abandon 后重试。请求内调度并发，使用原 LightRAG 队列，非后台任务；可在请求期间查询历史，不承诺离线常驻自动重试。M6 不应直接遍历所有历史作为有效事实。

## 试用
先完成 M1–M4，再向 /ontology/reviews/{review_id}/extract POST：
```json
{"chunks":[{"chunk_id":"REPLACE_WITH_CHUNK_ID","expected_revision":2}],"force":false}
```
GET /ontology/reviews/{review_id}/extractions 获取实例、属性、关系及原文证据。此为块级中间结果，尚非最终融合导出。测试使用原解析器、真实 SQLite/FastAPI/RDFLib、受控 LLM 返回文本；没有真实模型语义评估。真实私有 LightRAG 启动和页面构建仍待验收。

### 结果复用及进度修正

只复用当前决定最近一次成功结果且 execution_key 相同；切换模型后再切回，不返回一个不再是当前结果的历史版本。状态接口同时返回 current_complete/current_missing、running_attempts、latest_failed（按当前决定最新尝试统计）。强制重抽失败保留以前成功结果，同时明确显示最新失败。进度基于登记的决定与尝试；读取实际结果仍重新核对原文来源。放弃运行中的尝试及审核 revision 变化时，迟到的模型响应不得发布。

## 原审核页面接入（源码补丁，未编译验收）

0003-extraction-ui.patch 在已有 0002 基础上扩展真实 API 面板：审核/抽取进度、实际系统和用户提示词预览、单块/选中就绪块抽取、强制重抽、当前事实和证据、历史尝试和显式放弃。沿用原认证请求、Button/Table 及已有审核 Dialog；不另建文档管理或复制上传流程。锁定块仍可被选择用于抽取，但不能被重新匹配或覆盖。前端无后台自动任务，需刷新状态；预设自由文本试抽取目前 API 可用，独立管理页留 M7。补丁按顺序执行，不改 0002，兼容已应用 M4 补丁的安装。

### 补丁链升级修复

0003 修改 0002 创建的文件，原逐个 reverse-check 的脚本不能可靠识别已应用完整链。启动脚本现在只从固定 git commit 在临时目录重建补丁涉及的文件，比较实际源码是否为某个完整前缀，再应用缺失后缀。重复启动、M4→M5 增量升级、保留非补丁文件本地改动、拒绝覆盖补丁文件的未知本地改动均有回归测试。没有 reset/checkout/强制覆盖源码或运行数据；现有补丁均是普通文本修改。

## 最终验证

[CI 46803655359](https://github.com/Wavelet010/unstructToOnto/actions/runs/46803655359)（代码 `56f29d2a4256f73ee0975c65d85ba2de75a8c9e2`）：79 passed, 151 warnings in 8.62s；原 TrustGraph 源码检查、三个补丁格式检查成功，含三个真实临时 Git 仓库补丁链回归。真实 LLM、私有 LightRAG 完整服务与浏览器前端尚未验收。M6 必须以当前有效块级结果作为唯一事实贡献源，完整导出需重新验证全量来源及版本，不能直接使用历史尝试。
