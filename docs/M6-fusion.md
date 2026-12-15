# M6 当前有效事实归并及导出

## 设计
不重复进行文档解析/分块/向量化/LLM。原 LightRAG 普通图谱按实体名称、两端节点与描述摘要归并，不可保证完整类型、方向、多谓词、原文证据；因此不直接写入其图谱。M6 仅消费所选 review 的当前有效 M5 结果，原抽取历史不参与。原 ReviewService.load、ExtractionRegistry.current 的事务内部查询、M3 SchemaConstraints 与 TrustGraph normalization/TripleConverter/PROV-O 元数据复用。没有新图数据库、没有重复源文档或持久化二份融合结果。

## 身份与冲突
显式身份规则绑定 ontology_id/version/class_uri/key_attributes，允许复合键。必须在每一 mention 中有且仅有一个有效、类型/值/单位完全一致的键值且其值出现在自身原文证据中。此项仅检验字面存在，不证明业务身份。用户负责选择真正唯一的业务字段。没有规则、缺失或歧义键不合并。规则不推断跨类型/跨本体或跨文档身份；同名规范化仅作为消歧候选，不能自动合并。无身份规则的默认导出为独立 mention；局部 ID 绑定 attempt，重抽后可能改变，明确身份的 URI 在同一 review 内稳定。多值属性不代表必然矛盾（可能是不同时间的观测）；全部保留，标记 multiple_values。功能对象关系的不同目标单列冲突，不自动取舍。关系按 ontology_id、谓词URI、有向端点去重。全量证据不裁剪。同一文档/审核任务范围内归并，未实现跨文档身份管理、人工选择消歧结果。

## API
所有路径前缀 /ontology，原认证。
POST /reviews/{review_id}/fusion ：返回 JSON 预览。
POST /reviews/{review_id}/export ：默认 LightRAG 2.0 候选知识 JSON。
POST /reviews/{review_id}/export?format=native ：原生 unstruct-fusion-v1 JSON。
POST /reviews/{review_id}/export?format=ttl ：Turtle。
请求示例（版本及 URI 替换实际值）：

```json
{"identity_rules":[{"ontology_id":"devices","version":"REPLACE_WITH_64_HEX_VERSION","class_uri":"https://example.org/device#Device","key_attributes":["https://example.org/device#deviceId"]}]}
```

可提交空 identity_rules，不自动合并。下载时附上预览返回的 expected_snapshot_id，可防止用户在预览后下载到变更结果。请求规则按类型与键 URI 排序归一；规则暂为本次请求配置，不自动持久化为全局身份治理规则。
JSON 包含 entities（names/mentions/attributes.values/evidence）、relations、conflicts、disambiguation_candidates、sources、contributions、ontology_scope、coverage、snapshot_id。complete 指审核和抽取覆盖完整（用户明确 skip 除外），不代表模型语义准确，也不代表所有潜在重复实例已解决。证据指向 source 的 attempt/chunk，字符偏移仍以 parsed_chunk_content 为准。
TTL 用原 TripleConverter 生成 type/property/关系，注入 M6 已确定的 ID registry，属性通过 RDFLib 保留 datatype；普通 Turtle 不使用 RDF-star，以 RDF Statement 连接 PROV-O 证据、原文 quote、全部 span、单位。属性同值不同单位在普通三元组层可能相同，但独立 statement 保留单位和证据。仅实例与溯源/冲突元数据，不包含本体定义；JSON 是无损业务导出首选。

## 一致性
完整导出只针对一个 review，所有确认块必须有当前成功结果；明确 skipped 不需要调用模型或另建 attempt。存在 running 禁止导出。按100块复用原 source 校验，单一 SQLite 事务获取当前贡献；序列化后再次校验所有原文和 manifest。原 LightRAG 存储与 SQLite 无共同事务，因此是乐观检查，不声称分布式原子。每次按当前贡献重新构建，旧历史不会残留；不重新调用模型。大规模长文档全量合并和序列化仍需内存，待实测。当前模型输出为受控测试。

## M6 页面

0004 在已有 M4/M5 审核 Dialog 加入文档级融合预览：从实际本体 schema 选择身份字段（复合键）、显示实际覆盖/冲突/同名候选、分页查看实例/属性/关系及证据，按 preview snapshot 下载 JSON/TTL。复用原 Button/Checkbox/Table/认证 Axios，未重新编写文档管理。原 useLightragGraph.tsx 非多重无向图（UndirectedGraph）且 queryGraphs 绑定原图存储；直接复用原图合并会压缩谓词/方向，故 M7 再适配原 Sigma 图组件到有向多重图，M6 不伪造图形页面。补丁源上下文已从 0002+0003 顺序重建验证；未完成实际私有前端编译。

### 自查修正

- 导出读取仅保留审核版本/决定哈希/来源指纹等紧凑引用，二次 SQLite 复核仅读取当前尝试 ID 与状态，不再次加载全部成功结果；首次仍需要全量有效事实合并。
- ASCII 身份键必须匹配完整标识边界，拒绝 D-001 仅出现在 D-001-A、1 仅出现在 100 等情况；仍非语义蕴含证明。
- 功能对象关系存在不同目标时，JSON 将两条标为 conflicted；TTL 仅保留独立 RDF Statement（uo:asserted false）和完整证据，不同时直接断言两个目标，避免 OWL 功能属性推理错误合并目标实体。其余事实正常直接断言。完整 JSON 保留冲突值供消歧。

页面分页进一步直接复用原 PaginationControls（独立实例/关系页大小），不重写导航。增加真实 Git 检验 0002 新增审核组件、0003 及 0004 的实际 UI 补丁顺序 apply；不等于私有前端编译或原始文件改动完整应用。

## 最终验证

[CI 46805756265](https://github.com/Wavelet010/unstructToOnto/actions/runs/46805756265)（代码 `e57386ae1de5cc050ab258fc9d0f7942834a2a03`）：91 passed, 174 warnings in 12.88s；两个 job 均成功，四份补丁格式与实际新增 UI 补丁链顺序 apply 检查、TrustGraph 原源码检查通过。完整私有前端编译、真实服务/LLM、图谱投影及离线部署未验收。上一轮真实 UI apply 失败的重叠 hunk 已修复。


## LightRAG 2.0 兼容交换格式

默认 JSON 导出采用 LIGHTRAG_ONTOLOGY_CANDIDATES_JSON，schemaVersion=2.0；
source.system 使用接收端要求的 lightrag-edp 兼容标记，rawAttributes.producer
记录实际生产方 unstructToOnto。ontology=null，不重复上传本体定义。
实体 ID 复用归并 ID；属性使用原本体局部名称作为 properties 键，每个值及来源证据生成独立 assertion；
关系每条证据生成独立来源声明，保留有向端点及原关系 ID。完整属性 URI、单位、证据偏移、
别名、功能关系冲突等在 rawAttributes 中保存。未计算置信度时为 null。
evidence 为真实的当前审核文本块原文，不重新调用 LLM/Embedding。
快照 ID 由交换内容确定，exportedAt 使用快照最后贡献时间（无贡献时为审核创建时间），
保证同一快照重复下载的内容稳定。部分结果通过原有 allow_partial 导出，扩展字段标识覆盖情况。
接收端当前会忽略顶层 rawAttributes 扩展；需要完整诊断或无损还原时下载原生 JSON。
ontology-platform 接收端仍有 20 MiB/数量上限，超大文件需要分批处理；本适配层不静默截断。


## 容错与历史审核

- 审核使用创建时固定的本体版本；激活新版本不会使旧任务失效。原文内容变化、修订冲突仍需要重新确认。历史版本缺失仍拒绝。
- 允许已匹配块独立应用策略、提交抽取；空白块自动跳过，单块构建提示词失败独立记账。
- 支持 JSONL、完整数组、格式化 JSON 对象及分组对象（entities/attributes/relations）；多段 evidence 保留逐段原文位置。未定位的证据仍拒绝。多值和别名声明保留。
- reextract_mode=supplement 显式保留同一冻结决定下的已有事实；仅唯一同类型同名且证据重合时归并，不依赖跨调用局部 ID；replace 显式覆盖，旧尝试仍可查看。旧 force 参数保持原语义。
- 部分有效结果可在图谱目录查看、预览及导出；完整性表示快照覆盖，而非所有模型声明的语义正确性。跳过不要求创建模型尝试；运行中的新尝试单独标记。
- 不支持的部分 OWL 公理记为 warnings，兼容 JSON 对相关事实使用 schemaConforms=null，不声明已完成全 OWL 推理；无法解析或无法确定基本类/属性范围仍拒绝。
- 手动分块不受向量模型上下文限制，但向量匹配仍需要符合实际 Embedding 能力。超过128个预设不再拒绝；当前保留原加权排序算法。


## 一键全量导出

「全量导出（LightRAG 2.0）」直接调用现有 POST /reviews/{review_id}/export?format=json，传入
`{"identity_rules":[],"selected_classes":null,"allow_partial":true}`。
无需先读取类别、选择类别、设置归并主键或生成预览。无身份规则时保留独立实例提及，
不按同名强制合并；保留全部当前有效实体、属性、关系与证据（包括部分成功块）。
未完成块仍标记在覆盖/完整性元数据内；原文与快照一致性复核仍生效。
按类筛选和按主键归并的导出按钮保持原有行为，不受全量下载影响。
