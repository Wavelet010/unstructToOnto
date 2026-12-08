# M3：文本抽取模式预设

## 复用边界
原 LightRAG 的 `edp/profile_manager.py` 是 YAML 解析配置；原 TrustGraph `prompt/template/service.py` 负责模板服务，原 `TripleConverter` 提供继承约束匹配。M3 复用其原始继承判断、M2 的本体登记、LightRAG EmbeddingAdapter 与 TrustGraph FAISS。新增业务预设是原版不存在的功能，不重写原模板服务或分块。

预设用同一 workspace 的 ontology-registry.sqlite3，新增 profile_versions/profile_active 两张表。保存即发布，修改创建不可变内容哈希版本，停用只清 active；重新提交历史配置可恢复（本体版本必须仍有效），复制要求从未使用的目标 ID。旧预设随本体更新变为不可用，不自动迁移。不覆盖旧历史。没有单独草稿状态。

预设选中本体 ID、版本、完整 URI；类按类选择属性，关系有双端类型约束。父类只用于校验上下文，不隐式加入可抽取实例。正例含实体/属性/关系及对应原文证据，负例为预期空结果加解释。当前验证语法、引用、allowlist、继承、domain/range、functional object property、RDFLib 可验证的数据类型、证据原文包含关系；不保证语义蕴含，复杂 OWL 和跨文件关系仍受 M2 限制。scope_policy=expand 仅保存扩展意图，M4 再处理，不扩大现阶段预览范围。

## API（继承原 LightRAG 认证，前缀 /ontology/profiles）
| 方法 | 路径 | 用途 |
|---|---|---|
| PUT | /{id} | config + expected_version，创建或更新 |
| GET | / | 当前有效登记（包含 eligibility） |
| GET | /{id}?version=... | 详情/历史 |
| GET | /{id}/versions | 全部历史 |
| GET | /{id}/preview?version=... | 冻结本体定义及示例、规则 |
| POST | /{id}/copy | target_id、可选 name/version |
| DELETE | /{id}?expected_version=... | 停用 |
| POST | /match | text、ontology_ids、top_k、threshold |

新预设必须绑定有效本体版本；匹配仅返回当前版本全部在授权 scope 内的候选。可通过详情查询不在 TopK 的预设，M4 才负责选择/锁定和存储。

## 排序
使用原 TrustGraph FAISS 返回 cosine。描述文本=名称+描述+匹配说明+关键词；单独索引正向示例原文，不拼接输出 JSON；scope 得分用 M2 本体向量中预设选中元素的前 3 个平均；示例得分用最高 3 个正例平均。综合 0.4/0.4/0.2；没有正例时对存在的权重归一化。展示真实分项、原始命中及有效权重。默认阈值 0.3，TopK 10；尚未用真实语料校准。单次最多 128 个符合范围的预设，超出显式拒绝；缓存最多 4 组，重启按需重建。负例及排除说明不进行硬匹配或 LLM 判断，留给 M4/M5。

## 手动试用
先按 M2 上传 examples/device.ttl，得到实际 version。将 examples/inspection-profile.json 中的 REPLACE_WITH_UPLOADED_TTL_VERSION 替换为该值（不要用猜测的哈希）。然后向 PUT /ontology/profiles/inspection 提交 JSON，并调用 GET /ontology/profiles/inspection/preview。使用 POST /ontology/profiles/match 请求：
```json
{"text":"东门摄像机温度31.5℃，本次巡检完成。","ontology_ids":["devices"],"top_k":10,"threshold":0.3}
```
这里是匹配试运行，不是 LLM 试抽取。M5 才接入 TrustGraph 抽取 prompt/JSONL 解析与事实证据。M4/M7 扩展已有 UI，不制作占位页面。

## 验收
tests/test_profiles.py 新增版本、复制、停用、数据持久化、示例合法性、过期排除、实际 FAISS、共用 M2 索引、失败重试测试。实际 CI 结果见 DELIVERY.md。

### 实际回归记录

代码 commit `c0a36da5488decb1673ba3befd89dc90dd39707c`；[CI 46799658766](https://github.com/Wavelet010/unstructToOnto/actions/runs/46799658766)：43 passed, 81 warnings in 2.20s，两个 job 均成功。首次 CI 5 项失败来自 RDFLib Python numeric typed literal 校验状态，已修正为 RDFLib 词法验证并增加独立类型回归。实际模型尚未联调，排名测试使用确定性向量；中文样例已经真实 API、SQLite、RDFLib 通过保存校验。
