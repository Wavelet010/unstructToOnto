# M4 双路匹配及审核（后端）

## 使用范围
继承 M1 已准备、skip_graph=true 的原始文档；不重新分块。一次 review 绑定 document_id、source_revision、原 chunk IDs、授权本体版本和参数。review ID 独立，显式创建新任务不会覆盖旧任务。多个任务是独立快照，调用方必须选定 review_id；尚无全局唯一“当前任务”指针。所有接口继承原 LightRAG 认证。

| Method | 路径（/ontology 前缀） | 用途 |
|---|---|---|
| POST | /documents/{doc_id}/reviews | 创建：ontology_ids、mode、可选 fixed_profile、阈值与 TopK |
| GET | /documents/{doc_id}/reviews | 历史任务 |
| GET | /reviews/{review_id} | 任务配置 |
| GET | /reviews/{review_id}/chunks?offset=0&limit=50 | 原文本块+审核记录 |
| POST | /reviews/{review_id}/match | chunks=[{chunk_id,expected_revision}]，最多20块 |
| PUT | /reviews/{review_id}/chunks/{chunk_id} | action + expected_revision；profile/custom 可传 selections |
| POST | /reviews/{review_id}/apply-profile | chunks + profile（ID/version），最多100块 |
| GET | /reviews/{review_id}/chunks/{chunk_id}/final | 已确认或已跳过的配置，M5消费入口 |

初始块 revision=0。写入增加 revision。action: profile（指定任何当前授权预设，不依赖TopK）、custom（显式本体 URI/属性/关系）、auto（恢复最近自动建议，或 pending）、skip、confirm、lock、unlock。确认/跳过后才可锁定；已确认/跳过/手工草稿不能被自动 rematch 覆盖，需要先 auto；锁定后必须显式解锁。人工更改仅影响对应 chunk，其他块保持原 revision；批量应用/匹配失败整批不写。客户端不得传候选分数或自造确认结果。

mode: hybrid（预设通过阈值优先，否则本体）、ontology（本体建议）、profile（仅预设建议）、fixed（固定预设，依然展示双路分数）。无可用候选 pending。所有建议均需 confirm；自动免审、LLM 匹配精排、完整任务调度/实时进度尚未实现。strict 不自动扩大；expand 合并当前 M2 候选范围并重新校验。人工可显式更改范围；不兼容示例标记 excluded_examples（保留原预设历史）。最终配置包含完整定义、祖先上下文、预设版本、业务规则及兼容示例。祖先上下文不是可抽取类型。最终读取时校验文档及本体有效版本；已确认配置不随预设更新改写，未确认旧预设需重新选择。TTL 更新/停用时旧审核不可继续，需要创建新任务。

## 手工调用示意

先按 M1/M2/M3 注册文档、本体和预设，替换真实 ID/version：
```json
{"ontology_ids":["devices"],"mode":"hybrid","ontology_top_k":20,"profile_top_k":10}
```
向 POST /documents/{doc_id}/reviews 发送上述 JSON，取 review_id。GET /reviews/{review_id}/chunks 获得真实 chunk_id 和 revision。POST /reviews/{review_id}/match:
```json
{"chunks":[{"chunk_id":"REPLACE_WITH_CHUNK_ID","expected_revision":0}]}
```
PUT /reviews/{review_id}/chunks/{chunk_id}:
```json
{"action":"confirm","expected_revision":1}
```
读取 final 查看冻结配置，M5 尚未接入。手选可直接 action=profile + profile={profile_id,version}（即使未匹配）。selections 使用 M3 OntologySelection 格式。批量操作后重新读取 revision。

## 复用和限制
原 M2/M3 检索函数接受预计算 query/index，旧 API 保持；一批文本共享一次 query embedding 调用；本体索引只构建一次，不为 profile 子范围重复构建。M1 读取共享 _read_rows；M3 共享校验、原 TrustGraph 继承判断和 selected_schema。SQLite 只持久化配置及候选，不保存第二份源文档。源文档和 SQLite 不是单一事务，写入前再次校验，M5 必须在调用模型及写结果前复核源 fingerprint、审核 revision，不能假定读取 final 即永久锁。旧已确认结果的历史管理、抽取后失效/替换由 M5/M6 实现。当前仅后端 API，前端、自动全流程与实际模型部署仍未验收。

## 测试
新增 tests/test_reviews.py，覆盖双路实际 FAISS、批量向量、锁与并发 revision、手选 TopK 外预设、配置修改与示例排除、范围授权、版本/源文档变化、低分、严格/扩展/固定、失败回滚。实际结果见 DELIVERY.md。

## 原 LightRAG 审核入口（源码补丁，实际构建待验收）

新增 patches/0002-review-ui.patch，在原 DocumentManager 的 processed + metadata.skip_kg 文档行添加“本体匹配审核”，复用现有 Dialog/Table/Checkbox/Select/Button/PaginationControls、原 Axios 认证及续签。仅新建缺失的审核交互，真实调用 M4 API：任务选择与建立、原文分页、两路实际分数、任意授权预设手选、批量匹配/预设、人工范围编辑、确认/锁定/恢复/跳过。未制作单独文档管理页。当前本体/预设配置仍需 M2/M3 API，后续 M7 增加管理入口。

在有私有子模块权限的环境先 `bash scripts/apply-lightrag-patches.sh`，再按原 LightRAG 前端构建方法从 fixed-pkg/lightrag/lightrag_webui 构建并使用原 server。页面编译、交互和端到端仍待实际运行，不标记已验收。补丁不直接改 gitlink。

单块切换补充：action=ontology 直接采用已保存的原本体候选（经类级校验）；action=recommended_profile 直接采用已保存、过阈值且仍有效的首个预设候选。均视为人工决策，不重复调用 Embedding，保留原分数；auto 仍是恢复该任务原自动建议。页面对应三个按钮。无候选时返回 409，不扩大本体。

## 最终验证

[CI 46801672204](https://github.com/Wavelet010/unstructToOnto/actions/runs/46801672204)（代码 `4cec369b3a1869b267548c5f3c00be6dfc05f8f6`）：53 passed, 105 warnings in 4.03s，原 TrustGraph 生成源码核验通过，补丁格式检查通过。另从固定 LightRAG GitHub API 原文件核验 UI 补丁四个 hunk 上下文一致。不是完整前端编译或真实模型端到端测试。匹配任务按块写入，尚无自动免审、后台匹配任务或文档级抽取进度；M5 必须在正式抽取前确认就绪并复核来源与配置 revision。
