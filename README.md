# unstructToOnto

非结构化文档 → 本体约束实例、属性、关系及证据。以指定 LightRAG EDP 版本和 TrustGraph 为唯一上游。当前为分阶段开发，**不是可直接运行的完整应用**。

```bash
git clone --recurse-submodules https://github.com/Wavelet010/unstructToOnto.git
cd unstructToOnto
git submodule update --init --recursive
```

LightRAG 工程位于 `upstream/lightrag-edp/fixed-pkg/lightrag`，TrustGraph 位于 `upstream/trustgraph`。两个版本由 gitlink 固定；不要自行更新到分支最新版本。继续开发先读 [DELIVERY.md](DELIVERY.md) 和 [AGENTS.md](AGENTS.md)。

目标：复用原分块、解析、UI 及本体抽取；增加预设、可解释匹配与人工修改、证据输出。运行与验收状态见交付记录。
