# ontology-platform 导出本体兼容

本项目直接接受 `Wavelet010/ontology-platform` 导出的 Turtle 本体。兼容层保留原始 URI，并继续复用 TrustGraph 的解析、向量索引和三元组转换实现。

## 语义约定

ontology-platform 会复用同一个属性 URI，并为每个适用对象类型输出一条 `rdfs:domain`。本项目按导出方的数据模型将这些值解释为“任一适用类”，而不是把多个 domain 当作交集。例如：

```turtle
ex:description a owl:DatatypeProperty ;
    rdfs:domain ex:Device, ex:Zone ;
    rdfs:range xsd:string .
```

`description` 可用于 `Device` 或 `Zone`，以及它们的子类或等价类。

同时支持导出文件中的：

- 一个类具有多个直接 `rdfs:subClassOf`；
- 类之间以直接 URI 声明 `owl:equivalentClass`；
- 对象属性或数据属性具有多个直接 domain/range URI；
- 共享属性参与预设选择、示例验证、匹配依赖补全和最终 RDF 转换。

匿名 OWL 类表达式、Restriction、union/intersection、imports 等 ontology-platform 当前不会导出的高级公理仍会明确报错，因为它们需要独立的推理或约束实现。

## 已有数据升级

服务启动时会检查 schema 语义版本，并用注册表中保存的原始 TTL 自动重建旧派生数据。因此升级后不需要删除或重新上传已有本体。若上传相同字节版本，也会刷新其派生 schema。

