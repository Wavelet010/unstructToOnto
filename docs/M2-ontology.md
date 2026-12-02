# M2a 本体解析与版本登记

复用固定 TrustGraph 的 `OntologyParser.parse_jsonld` 与 CLI `to_jsonld` 原始代码（仅拆出依赖闭包）。不直接 import 整个 ontology service，避免引入 Pulsar/Kafka 等运行时。生成代码由固定子模块可重建；不得修改生成文件。RDFLib 只用于原 TTL 解析前的兼容性检查、原始完整 URI 记录；不另写本体解析算法。

版本：TTL 原字节 SHA-256，原文件及 schema 持久化至 workspace 下的 ontology-registry.sqlite3。新增库仅存本体配置，不复制文本或图谱，不需要部署新数据库服务。原项目没有独立本体版本管理；SQLite 事务保证更新/停用不会覆盖并发修改。删除为停用，历史仍可访问。

当前适用范围：显式 owl:Class、owl:ObjectProperty、owl:DatatypeProperty，单一命名父类/domain/range/inverse，原始 URI 及范围 URI 保存；未声明 domain/range 不强制补造。原版 parser 按 local name 取键且只取一个父类/范围，因此对冲突、多继承、匿名表达式、imports、跨文件未解析引用等显示 issues 并禁止自动匹配，而不是静默丢失公理；可上传查看原文。OWL 推理及跨文件引用解析未完成。注意这些检查不构成完整 OWL 验证器。

测试及 API 状态见 DELIVERY.md。

## M2b API 与向量选择

在已安装原版 LightRAG API 依赖的环境执行 `python -m pip install -r requirements-ontology.txt`，继续使用 `scripts/serve.sh`。生成文件一致性：`python scripts/sync-trustgraph-core.py --check`（需要完整子模块）。相对 IRI 使用稳定 base `https://unstruct.invalid/ontology/{ontology_id}/`，显式 @base 优先。正式本体建议全部采用显式 URI。

| HTTP | 路径（前缀 /ontology） | 用途 |
|---|---|---|
| POST | /schemas | multipart: ontology_id, file(.ttl), expected_version(更新时) |
| GET | /schemas | 当前有效本体与兼容性 |
| GET | /schemas/{ontology_id}?version=... | URI、类、属性、关系、问题 |
| GET | /schemas/{ontology_id}/versions | 历史版本 |
| GET | /schemas/{ontology_id}/ttl?version=... | 原始 TTL 下载 |
| DELETE | /schemas/{ontology_id}?expected_version=... | 停用 |
| POST | /documents/{doc_id}/chunks/{chunk_id}/match | JSON: ontology_ids, top_k, threshold |

匹配请求必须引用 M1 完成的 skip_graph 文档；不重新分块。原始候选包含 rank、真实 cosine score、是否通过阈值、原始完整 URI、匹配文本、定义、版本。子集采用原 service 的一次依赖扩展，分别按本体分组，标记 vector/dependency；不自动生成不存在的相似度。无命中明确返回 no_match。暂不保存人工选择，M4 将负责。

索引使用原 TG `InMemoryVectorStore`、`_embed_ontology`、`_element_text`、`_resolve_dependencies`，适配 LightRAG EmbeddingFunc。缓存键为当前本体版本组合，最多 4 组，重启后按需建立；不同 worker 独立缓存。原 TG 吞掉部分失败，因此适配器检查完整索引，不发布部分成功状态。查询与索引使用 LightRAG 的 query/document context。TTL 更新和停用后旧缓存不能被新的 active scope 命中。

### 仍需验收

本阶段测试覆盖真实 RDFLib/TrustGraph parser、SQLite、FastAPI 及实际 FAISS（测试向量非真实模型）。本地 DNS 仍无法访问 GitHub，faiss 未安装，真实上游服务/真实模型/浏览器验收尚未执行。新增 CI 负责完整子模块一致性和 adapter 单元测试，执行结果以 Actions 记录为准。当前无本体管理页面，先用原服务 Swagger 或 HTTP API；M3/M4 结合原 UI 组件开发。单次依赖扩展不是 OWL 推理，深层依赖闭包、跨文件引用、完整约束校验尚未支持。

示例匹配 body:
```json
{"ontology_ids":["devices"],"top_k":20,"threshold":0.3}
```

### 回归与 CI 自查补充

初版 CI 的 checkout 失败，原因是 LightRAG 子模块为私有仓库，默认 GitHub Actions token 无法克隆。现拆分为 adapter-tests（只检出目标仓库）和 trustgraph-source-check（只拉取公开 TrustGraph 子模块）。未修改任何仓库可见性或权限；M1 真实联调仍需有 LightRAG 访问权的环境。

索引改为直接从不可变的已解析 schema 恢复原版 dataclass，不再重复解析 TTL；匹配结束只读取 active version 检查变化。缓存仍为进程内最多 4 组。本体兼容性不依赖 FAISS 安装状态。

## 已验证结果（2026-12-01，UTC-08:00）

- 验证代码 commit `96616b7213ac71eb01af4a7b279e1fda2d71b5af`；[GitHub Actions 46798037884](https://github.com/Wavelet010/unstructToOnto/actions/runs/46798037884) 两项均成功。
- adapter-tests：Python 3.11，真实 RDFLib 7.6.0 / FAISS CPU 1.16.0 / SQLite / FastAPI，**25 passed, 41 warnings**。Embedding 为确定性测试向量，不是实际模型服务器。
- trustgraph-source-check：检出固定 TrustGraph commit，执行生成代码 `--check` 成功（逐字节一致）。
- 本地最后一轮：22 passed, 3 skipped, 32 warnings；所有改动源文件与对应远程 git blob SHA 一致。FAISS 仅在 CI 完整运行。
- 尚未完整检出或运行私有 LightRAG 服务；未验证真实模型、真实文档端到端抽取或浏览器页面。源检查和适配层测试不能代替 M1 实际服务验收。

## 手动联调样例

本体样例：`examples/device.ttl`。在实际运行目录安装依赖并通过 `scripts/serve.sh` 启动原 LightRAG，使用现有上传页面勾选 skip_graph，上传原文例如“东门摄像机 D-001 位于 Z-001 区域，温度为31.5℃”。原服务认证按实际配置传递；下面命令省略认证头，替换 BASE、DOC_ID、CHUNK_ID：

```bash
curl -X POST "$BASE/ontology/schemas" -F ontology_id=devices -F file=@examples/device.ttl
curl "$BASE/ontology/schemas/devices"
curl "$BASE/ontology/documents/$DOC_ID/chunks"
curl -X POST "$BASE/ontology/documents/$DOC_ID/chunks/$CHUNK_ID/match" \
  -H 'Content-Type: application/json' \
  -d '{"ontology_ids":["devices"],"top_k":20,"threshold":0.3}'
```

检查 candidates 是否给出真实分数、原 URI、实际向量化文本和候选排序；subsets 是否区分 vector/dependency；阈值不足时应显式 no_match。示例只是验收输入，不预填假分数。首次索引在匹配请求中按需建立，后续同版本组合复用内存索引。
