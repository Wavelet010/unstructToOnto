# M2a 本体解析与版本登记

复用固定 TrustGraph 的 `OntologyParser.parse_jsonld` 与 CLI `to_jsonld` 原始代码（仅拆出依赖闭包）。不直接 import 整个 ontology service，避免引入 Pulsar/Kafka 等运行时。生成代码由固定子模块可重建；不得修改生成文件。RDFLib 只用于原 TTL 解析前的兼容性检查、原始完整 URI 记录；不另写本体解析算法。

版本：TTL 原字节 SHA-256，原文件及 schema 持久化至 workspace 下的 ontology-registry.sqlite3。新增库仅存本体配置，不复制文本或图谱，不需要部署新数据库服务。原项目没有独立本体版本管理；SQLite 事务保证更新/停用不会覆盖并发修改。删除为停用，历史仍可访问。

当前适用范围：显式 owl:Class、owl:ObjectProperty、owl:DatatypeProperty，单一命名父类/domain/range/inverse，原始 URI 及范围 URI 保存；未声明 domain/range 不强制补造。原版 parser 按 local name 取键且只取一个父类/范围，因此对冲突、多继承、匿名表达式、imports、跨文件未解析引用等显示 issues 并禁止自动匹配，而不是静默丢失公理；可上传查看原文。OWL 推理及跨文件引用解析未完成。注意这些检查不构成完整 OWL 验证器。

测试及 API 状态见 DELIVERY.md。
