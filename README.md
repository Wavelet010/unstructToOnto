# unstructToOnto

非结构化文档 → 本体约束实例、属性、关系及证据。以指定 LightRAG EDP 版本和 TrustGraph 为唯一上游。当前 M1–M6 后端与 M7 第一批管理/任务界面已接入；**完整原服务/前端/真实模型及离线部署仍未验收**。各阶段历史状态见 DELIVERY.md；当前使用入口见 M7 文档。

```bash
git clone --recurse-submodules https://github.com/Wavelet010/unstructToOnto.git
cd unstructToOnto
git submodule update --init --recursive
```

LightRAG 工程位于 `upstream/lightrag-edp/fixed-pkg/lightrag`，TrustGraph 位于 `upstream/trustgraph`。两个版本由 gitlink 固定；不要自行更新到分支最新版本。继续开发先读 [DELIVERY.md](DELIVERY.md) 和 [AGENTS.md](AGENTS.md)。

目标：复用原分块、解析、UI 及本体抽取；增加预设、可解释匹配与人工修改、证据输出。运行与验收状态见交付记录。

## 当前可验证的阶段 M1

已新增原版 LightRAG 分块读取 API，复用已有 skip_graph 上传及原始解析/分块/存储流程。完整使用方式、接口与验收步骤见 [M1 分块接入](docs/M1-chunk-bridge.md)。本地新增模块的 10 项单测已通过，实际原版服务与模型联调仍待验收。尚未实现 TTL 上传、TrustGraph 运行态抽取、预设和匹配审核。

继续开发请先检查 DELIVERY.md 中的 M1 验收限制；严禁以占位页面或模拟抽取结果冒充已完成模块。

## M2 本体解析、管理及候选匹配

安装原 LightRAG API 依赖后，再安装 `requirements-ontology.txt`。从原服务 Swagger 使用 `/ontology/schemas` 上传 TTL、查看版本，再使用 `/ontology/documents/{doc_id}/chunks/{chunk_id}/match` 查询真实本体向量候选。详见 [M2 接入说明](docs/M2-ontology.md)。当前没有本体管理 UI、人工审核、预设或最终抽取实现。

M2 适配层回归：[CI 46798037884](https://github.com/Wavelet010/unstructToOnto/actions/runs/46798037884) **25 tests passed**，TrustGraph 生成源文件一致性检查通过。提供 [测试本体](examples/device.ttl)。真实 LightRAG 服务和 Embedding/LLM 尚未端到端验收。私有 LightRAG 子模块需有仓库访问权；默认 GitHub Actions token 不足以检出该私有仓库。

## M3 文本抽取模式预设

新增版本化业务预设及冻结范围预览、示例校验和匹配 API。使用 [M3 接入说明](docs/M3-profiles.md) 和 [预设示例](examples/inspection-profile.json)。真实模型试抽取及人工确认仍待 M4/M5。

M3 验收：[CI 46799658766](https://github.com/Wavelet010/unstructToOnto/actions/runs/46799658766) **43 tests passed**，TrustGraph 生成源码校验通过；真实模型试抽取、M4 人工确认及前端仍待实现。

## M4 双路匹配与审核

[原方案核对](docs/PLAN-AUDIT-M4.md)；[审核 API 与冻结配置](docs/M4-review.md)。从已准备的原始文档创建审核任务；双路匹配、手选、确认、锁定与批量 API 已接入，尚无真实页面/LLM 抽取。

M4 后端 [CI 46801062870](https://github.com/Wavelet010/unstructToOnto/actions/runs/46801062870) 52 项通过。新增原 LightRAG DocumentManager 审核入口补丁，实际前端构建与页面验收仍需私有仓库权限。

M4 最终回归：[CI 46801672204](https://github.com/Wavelet010/unstructToOnto/actions/runs/46801672204) **53 tests passed**；补丁格式、TrustGraph 原源码一致性通过，完整 LightRAG 前端构建仍未验收。

## M5 本体约束抽取

[正式抽取与证据契约](docs/M5-extraction.md)：冻结审核配置、真实 prompt 预览、隔离试抽取、原 LightRAG extract role 模型调用、逐事实证据、持久化历史与局部重抽。当前为块级结果，M6 再归并/导出。真实模型和 UI 尚未验收。

M5 最终回归：[CI 46803655359](https://github.com/Wavelet010/unstructToOnto/actions/runs/46803655359) **79 tests passed**，原 TrustGraph 源码、补丁格式和补丁链升级测试通过。原审核页抽取面板补丁已提交；实际模型及完整私有前端仍待验收。

## M6 知识归并及导出

[归并与导出契约](docs/M6-fusion.md)：显式身份属性规则、当前事实快照、多值/关系冲突、完整证据、JSON 与类型化 Turtle；不重新调用模型。单 review/单文档，默认无规则不合并。

M6 最终回归：[CI 46805756265](https://github.com/Wavelet010/unstructToOnto/actions/runs/46805756265) **91 tests passed**；TrustGraph 原源码、四份补丁格式、实际新增页面补丁链 apply 成功。完整私有 LightRAG 前端/服务及真实模型仍待 M7。

## M7 第一批：管理 UI 与文档任务

[真实构建与验收入口](docs/M7-integration.md)：在原文档工具栏新增本体/预设管理，复用范围编辑；文档级持久化匹配/抽取/明确免审任务；提供原 UI TypeScript/Vite 构建和实际服务 smoke 脚本。**尚未完成完整私有源码构建及真实模型验收**，上传时选模式、图谱与离线镜像仍待后续。

M7 第一批最终回归：[CI 46812830779](https://github.com/Wavelet010/unstructToOnto/actions/runs/46812830779) **96 tests passed**，七份补丁格式、实际新增 UI 顺序 apply、TrustGraph 源码一致性成功。M7 整体仍未完成。

## M7 第二、三批：上传即配置、图谱与离线部署

上传时选择版本化本体、预设、审核策略，原 track_id 自动衔接；M6 完整快照接入原有向多重图显示。[CI 46820294149](https://github.com/Wavelet010/unstructToOnto/actions/runs/46820294149) 107 tests passed，实际浏览器/真实模型仍未验收。

离线部署（联网同架构 Linux 构建机、Docker Compose v2、私有 LightRAG 仓库访问权限）：

```bash
git submodule update --init --recursive
bash scripts/build-offline.sh /path/to/new-offline-bundle
```

完整成功后复制整个输出目录，按 [离线部署说明](deploy/README-offline.md) 配置模型并启动。原 Dockerfile/Bun/uv/entrypoint/单服务 Compose 复用，输出镜像包含本体适配层及全部前端补丁。此环境无 Docker，尚未实际生成镜像或运行真实模型。可选手动 Private native build validation 工作流需自行配置私有库只读 token，不上传镜像、私有源码或构建日志，失败需本地复现诊断。

M7 第三批最终回归：[CI 46822543074](https://github.com/Wavelet010/unstructToOnto/actions/runs/46822543074) **112 tests passed**。本轮已提交离线构建与部署入口，真实 Docker 镜像、完整前端和真实模型仍未验收；详见 DELIVERY.md。
