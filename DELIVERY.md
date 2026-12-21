# 阶段交付记录

## 2026-12-16 取消知识导入 LightRAG 登录

- 新增补丁 0030，保留上游原工作台，移除 `lightrag_webui/src/features/LoginPage.tsx` 和账号密码请求；`AppRouter` 不再以认证状态阻止进入工作台，旧 #/login 直接转主页。状态请求失败不再被误判为开启鉴权，API 返回错误不再跳转登录。原有访问令牌仅作旧客户端兼容，不限制访问。
- `lightrag/api/config.py` 不使用旧账号和服务访问密钥配置；`lightrag_server.py` 的 /auth-status 返回开放状态，旧 /login 不收表单、不校验用户，仅返回同一开放状态；`utils_api.py` 开放模式直接放行，不在 Swagger 注册密码认证方案，浏览器遗留旧 token 也不阻塞。Windows Compose 和离线启动脚本覆盖旧服务账号、访问密钥；LLM 与 Embedding 接口认证不变。只在受信网络运行。
- 实际读取固定 47f67ae9 源码，重放所有涉及改动文件的已有补丁，再检查并应用 0030；Python 语法检查及 `tests/test_open_extraction_service.py` 4 项隔离契约通过（原生函数 AST 隔离执行，真实 FastAPI HTTP，不加载模型）。未构建完整 WebUI 或镜像，未实测 Windows/离线机；在构建机使用固定基线、运行 `bash scripts/build-webui.sh` 后重建镜像。没有修改子模块 gitlink、存储、抽取或导出逻辑。

## 分机集成修正：原版页面与透明交接

- 以 PR #3 原界面为基线，不重写文档、分块、预设、抽取、图谱和导出。补丁 0029 仅修正 `lightrag/api/lightrag_server.py` 的 Swagger OpenAPI、静态脚本/样式和 OAuth 路径，以及 `lightrag_webui/src/components/retrieval/ChatMessage.tsx` 的原生 `/assets/` 文档图片路径前缀。独立运行时空前缀仍保持原行为。
- 删除之前新增的项目/版本发现接口及绑定配置；接入只使用原生 LIGHTRAG_API_PREFIX，原 combined_auth 不变。原单文档和全局导出响应及 Content-Disposition 命名直接复用。
- 基于 GitHub 读取的固定 47f67ae9 源码，0029 `git apply --check`、实际 Swagger 空前缀和代理前缀 HTTP 契约测试及 Python 语法检查通过。未重新构建完整 WebUI 或 Docker；完整套件及真实双机模型、图片展示尚待验收。未修改 Git 子模块或原业务抽取逻辑。

## ontology-platform 分机集成（基于 PR #3）

新增受原 combined_auth 保护的版本/项目/前缀发现接口和复用 FusionService、保存身份规则的直接导出入口；保留原生 WebUI、图谱源及文档操作。部署使用原生 LIGHTRAG_API_PREFIX，不引入新的前端组件、任务队列或存储。服务端配置见 deploy/offline-docker24-amd64/README.md。当前没有完成双机真实模型、浏览器和离线镜像构建验证。

## 2026-12-12 PR #1 本地部署完成（新镜像、Ollama 联通与运行态页面验收）

- **镜像与容器**：宿主 PowerShell 成功执行 `deploy/windows-local.ps1`，基于当前工作树完成 `Dockerfile.windows-local` 全部 17 个构建步骤；离线依赖导入检查（FastAPI、FAISS、NumPy、PyParsing、RDFLib 7.6.0、LightRAG 与适配层）通过。生成镜像 `unstruct-to-onto:windows-local`（manifest list `sha256:5a1228dbbda4481811bf567633e3110b9fe381cca9d9f1c8a6203351fa5d8387`），新容器 `deploy-lightrag-1` / `7e186d6a89db` 已替换旧容器并保持 `9623:9621` 映射。
- **模型联通**：首次启动停在 Embedding 初始化，原因是 Ollama 桌面端的 `Expose Ollama to the network` 关闭，容器无法访问 `host.docker.internal:11434`。经用户明确授权后开启该设置；容器随后完成 `qwen3:8b` 与 `bge-m3:latest` 配置初始化、载入现有持久化数据并输出 `Application startup complete`。
- **运行态验证**：`http://127.0.0.1:9623/health` 返回 `status=healthy`；WebUI 已从旧资源 `index-B4Yswkdn.js` 切换为 PR #1 构建产物 `index-BAR29sU8.js`。浏览器实际加载“文档 / 本体与预设 / 知识图谱 / API”页面且控制台无错误；OpenAPI 注册 55 个 `/ontology/` 路径，包含文档 chunks、rechunk、source-range、strategy、逐块 extraction queue/status/history、review job 与 chunk edit 等 PR #1 工作流接口。
- **页面验收边界**：已从现有文档列表打开“文档本体抽取工作台”，弹窗正常呈现；当前持久化数据没有活动本体，页面按预期提示先上传 TTL，因此本轮未创建审核任务，也未执行真实模型抽取、证据导出或融合入库。现有文档与数据卷未删除、未重置。
- **安全说明**：LightRAG 对宿主仍由 Compose 的 `BIND_HOST=127.0.0.1` 限制为本机访问；Ollama 网络暴露开关已开启以供 Docker 访问，若机器处于不可信局域网，应额外用主机防火墙限制 11434，或在停止本部署后关闭该开关。

## 2026-12-08 PR #1 本地续部署（0017 冲突修复，真实启动受沙箱权限阻塞）

- **状态与 PR 核对**：主仓库仍在 `codex/document-chunk-workflow`，基线 HEAD 为 `df941778e8d8e54214b7e04517056d2b89177856`。修复前通过 GitHub PR #1 的 head `17891ed39921771526befdfc4fbd422920483f58` 逐文件核对，25 个变更文件本地 Git blob 全部一致，确认此前 PR 补丁已完整落到主仓库工作树。未重置、覆盖或清理既有修改。
- **0017/0018 修复与依赖**：确认 0018 已完整应用；0017 普通检查失败源于补丁文件与工作树的空白/换行格式差异，`--ignore-space-change` 检查通过，0016 重放态与当前两个页面内容一致。以最小补丁补入 0017：更新 `OntologyReviewDialog.tsx`、`OntologyExtractionPanel.tsx`，新增 `OntologyDocumentLayoutPanel.tsx`。从固定子模块提交顺序重放 0001–0018 后，29 个补丁目标文件与当前子模块 Git blob 全部一致；0017、0018 反向检查均通过。
- **前端真实构建**：`npx tsc --noEmit` 通过；`npm run build` 通过，Vite 8.3.5 转换 5377 个模块，生成 `index-BAR29sU8.js` 并写入原 LightRAG `lightrag/api/webui`。仅有 Vite 对未来 native config loader 的兼容警告，无 TypeScript 或构建错误。
- **本地回归**：短临时路径、UTF-8 与 Git longpaths 环境下，`tests/test_patch_chain.py` 为 4 passed；`tests/test_offline_packaging.py -k 'not deployment_shell_syntax_and_missing_config'` 为 4 passed、1 deselected。完整 `pytest tests` 未通过收集：系统 Python 缺 FAISS，项目 `.venv` 缺 pytest/Pydantic/FastAPI/RDFLib；vendored RDFLib 7.6.0 可用，但系统 Pydantic 仍为 1.10.26。尝试向 `.venv` 安装依赖被代理/沙箱套接字权限阻断，未将未执行测试记为通过。
- **宿主与沙箱区分**：Docker Desktop 图形界面显示 Linux Engine 正在运行，`deploy` compose 组在运行，另一个 `lightrag onto windows` 单容器已停止；Docker named pipe 实际存在。但 Codex 终端访问 named pipe、WSL、127.0.0.1 端口均返回 Access denied/WinError 10013。原 Windows 脚本实际执行停在 `docker info`，错误为 `Docker Desktop Linux Engine is not available to this terminal`。这是 Codex 沙箱 ACL，不是宿主 Docker 未启动。
- **现网与模型状态**：宿主 Chrome 中 `http://127.0.0.1:9623/webui/#/` 可访问且原文档数据仍在；刷新后加载旧资源 `index-B4Yswkdn.js`，与本轮新产物不同，因此不能称本轮镜像已部署。Ollama 宿主应用当前未运行；自动启动需要宿主应用授权且等待超时。未启动停止容器、未修改 `.env`、未删除卷或持久化数据。
- **可复现性问题**：主仓库 gitlink 为本地快照提交 `cfb52d20c4e703392b4674608bef8fe2bf6a3a51`，而既有构建说明/补丁基线指向上游 `47f67ae9dd9c20542e4fb772cf8779b953c25c3a`；PR 说明及 GitHub 读取均表明 `cfb52d20...` 远端不可获取。当前机器可继续使用本地快照与基础镜像 tar，但全新 clone 不能仅靠 gitlink 复现，需后续将 gitlink 指向可访问的固定上游提交或发布可审查的镜像/源码快照；本轮未擅自改动 gitlink。
- **下一步入口**：在宿主终端先启动 Ollama 并确认 `qwen3:8b`、`bge-m3:latest`，再执行 `powershell -ExecutionPolicy Bypass -File .\deploy\windows-local.ps1`；成功后核对 9623 页面加载 `index-BAR29sU8.js`，在容器内执行完整 pytest，并进行上传→解析→六策略分块→匹配审核→逐块抽取→证据/导出端到端验收。
- **复用反思**：本轮只修复既有补丁链和部署，不新增解析、分块、模型队列或 UI 基础设施；前端继续复用原 LightRAG 组件与输出目录，后端继续复用既有适配测试和 vendored RDFLib。

## 2026-12-06 本地容器实测与契约验收（P0/P1/P2）

- **容器内 Pydantic 2 + FAISS + FastAPI 契约验收发现并修复 1 处真实缺陷**：`profile_registry.py::migrate_draft` 调用 `OntologyRegistry._view` 时多传了 `db` 参数导致 `TypeError`；已修正为 `self.ontologies._view(self.ontologies._record(db, oid, row["version"]))` 并重新构建镜像。
- **已执行并通过的容器与运行态验证**：
  - 在 `unstruct-to-onto:windows-local` 镜像（真实 Pydantic 2 + FastAPI + FAISS + RDFLib 7.6.0 + SQLite）中通过全部 **9 项 P0/P1/P2 FastAPI 契约检查**：多 domain 本体上传、`POST /ontology/profiles/trial-draft`（预览与模型试抽不落库）、`use_heading_context` 标题上下文召回、`batch-action`、`allow_partial=false` 409 门禁 vs `allow_partial=true` 先行抽取、`POST /ontology/documents/summaries`、`confirm-auto`、单块失败不中断批处理与重试复用、`PUT/POST /ontology/fusion/identity-rules` + `GET /ontology/completed-reviews` + `POST /ontology/reviews/{id}/graph-latest`、`POST /ontology/profiles/migrate-draft` URI 差异迁移、`clone_from_review_id` 跨版本克隆；
  - `powershell -ExecutionPolicy Bypass -File .\deploy\windows-local.ps1` 构建并启动 `deploy-lightrag-1` 成功；
  - 实时探活 `http://127.0.0.1:9623` 通过：`status=healthy`，`/openapi.json` 全部 9 个新增路由注册完整，`/webui/` 返回最新编译产物 `index-B4Yswkdn.js`，`/ontology/schemas`（当前 1 个活动本体）与 `/ontology/completed-reviews` 实时响应正常。
- **尚未执行**：
  - 运行态镜像未预装 `pytest`，原 138 项历史 pytest 全集尚未在容器内安装 pytest 跑完（本轮通过等价 FastAPI TestClient 覆盖了全部新增 P0/P1/P2 路径，宿主运行了 7 项补丁链/SQLite 回归 + 4/5 项离线打包检查，其中 `bash -n` 项受 Windows 沙箱 WSL 权限限制失败）；
  - 人工在浏览器打开 `http://127.0.0.1:9623/webui` 配合真实 Ollama（`qwen3:8b` + `bge-m3:latest`）完成长文档端到端交互与抽取准确率验收仍待执行。

## 2026-12-06 易用性优化 P2（匹配调优、版本迁移/克隆与中文错误引导，待容器端到端验收）

### 本轮已完成（P2-1 ~ P2-3）
- **P2-1 匹配阈值可视化调节 & `heading_breadcrumb` 标题上下文增强**：
  - 后端 `review_models.py` / `review_service.py`：`ReviewCreate` 新增 `use_heading_context: bool = False`（默认 `false` 保持旧契约兼容）；新增 `match_query_text(row, use_heading_context)`，仅在向量召回时将 `heading_breadcrumb` 拼在 `content` 前参与匹配，绝不改写原文也不作为抽取证据；
  - 前端 `OntologyUploadSelector.tsx`（记住 `localStorage` 配置）与 `OntologyReviewDialog.tsx`（新建审核表单）均暴露 `ontology_threshold` / `profile_threshold` 滑块（0.00–0.90）与「匹配时附带章节标题上下文」开关（前端默认勾选）。
- **P2-2 版本升级辅助迁移 & 审核布局/决策克隆**：
  - 抽出共享无副作用投影函数 `profile_validation.py::project_selections(selections, target_schemas)`，复用 `SchemaConstraints` 与 `by_uri` 计算版本升级后的合法 URI 保留集与差异报告；
  - `profile_registry.py` / `profile_routes.py` 新增 `POST /ontology/profiles/migrate-draft`（不写库、不自动发布），返回迁移后草稿配置与差异报告（已升级版本、移除本体/类/属性/关系、需调整示例）；前端 `OntologyProfileDialog.tsx` 在失效本体横幅新增「一键基于最新本体生成迁移草稿」按钮与差异报告面板；
  - `review_models.py` / `review_registry.py` / `review_service.py`：`ReviewCreate` 新增 `clone_from_review_id`，`create_with_clone` 在同文档且源版本一致前提下，原子克隆历史人工分块派生配方、布局版本、已跳过块，并将仍合法的旧范围投影后以 `draft`（未锁定、不自动确认）继承，失效块自动回退 `pending`；前端 `OntologyReviewDialog.tsx` 新建审核支持下拉选择继承来源并展示继承汇总提示。
- **P2-3 错误码中文化与恢复引导**：
  - 新增 `src/utils/ontologyErrors.ts`（`formatOntologyError`），将常见后端英文契约异常（本体升版、未全审、revision/layout 冲突、锁状态、未开启本体上传模式、Embedding/LLM 不可用、Token 超限、生成型非原文块、严格预设越界等）翻译为「中文原因 + 恢复操作指引」并保留原始信息，统一接入全部 10 个本体前端组件与 `GraphViewer.tsx`。
- **补丁与构建**：生成可审查增量补丁 `patches/0016-p2-quality.patch`（11 个前端文件，含新增 `utils/ontologyErrors.ts`），已通过 `tsc --noEmit` 与 `vite build` 写入原生 `lightrag/api/webui`。

### 本轮实际执行的验证与未执行项
- **已执行并通过**：
  - `python -m compileall -q unstruct_to_onto tests` 通过；
  - `npx tsc --noEmit`（TypeScript 6.0.3）0 错误通过；
  - `npm run build`（Vite 8.3.5）构建成功，转换 5376 模块写入 `upstream/lightrag-edp/fixed-pkg/lightrag/lightrag/api/webui`；
  - `git apply --numstat patches/0016-p2-quality.patch` 通过；
  - `pytest tests/test_patch_chain.py tests/test_p0_logic.py -v`：**7 passed**（`0002`→`0016` 真实 Git 补丁链顺序 apply 验证 + 真实 SQLite/RDFLib 下 P0/P1/P2 核心回归，含 `project_selections` URI 差异投影与 `create_with_clone` 跨版本克隆人工分块/跳过/草稿）。
- **尚未执行（待 Docker / Pydantic 2 环境验收）**：
  - 本轮及 P0/P1 新增的 FastAPI 契约测试（`tests/test_profiles.py::test_migrate_draft_reports_diff_and_keeps_valid_uris`、`tests/test_reviews.py::test_clone_review_and_heading_context_match` 等）因宿主 Python 为 Pydantic 1.10.26（缺 `StringConstraints`）未在宿主执行，需在项目 Docker 镜像（Pydantic 2 + FAISS）内执行全量 pytest；
  - 宿主机 `powershell -ExecutionPolicy Bypass -File .\deploy\windows-local.ps1` 构建镜像、启动服务、浏览器全流程与真实 Ollama 模型（`qwen3:8b` + `bge-m3:latest`）联调验收尚未执行。

### 总进度与后续入口
- [x] **P0 止血与卡点修复**（补丁 `0014`）
- [x] **P1 工作台重构、原文高亮、草稿试抽与图谱快照**（补丁 `0015`）
- [x] **P2-1 匹配阈值可视化调节 & 标题上下文增强**（补丁 `0016`）
- [x] **P2-2 预设 URI 差异迁移草稿 & Review 布局/决策克隆**（补丁 `0016`）
- [x] **P2-3 错误信息中文化与恢复引导**（补丁 `0016`）
- [ ] **下一步验收入口**：在宿主机终端运行 `powershell -ExecutionPolicy Bypass -File .\deploy\windows-local.ps1` 重建本地容器镜像，并在容器内跑全量 `pytest` + 浏览器实测上传→匹配→审核→抽取高亮→归并导出→图谱切换全链路；可选 LLM 精排、人工消歧合并留待真实验收反馈后再按需评估。

### 复用反思
P2 复用 `SchemaConstraints`、`by_uri`、`validate_selection`、`validate_examples`、`freeze_assignment` 与 `ReviewRegistry` 同一 SQLite 事务，没有新建数据库表、没有引入第二套向量匹配或前端状态库；前端错误翻译通过单一工具函数集中收敛，所有子模块改动均完整记录于 `0014`–`0016` 顺序补丁中。

## 2026-12-06 易用性优化 P1（工作台重构、原文高亮、草稿试抽与图谱快照，P2 待续）

### 本轮已完成（P1-1 ~ P1-4）
- **P1-1 顶栏与独立「本体与预设」全屏工作页**：
  - `stores/settings.ts`、`App.tsx`、`SiteHeader.tsx`：顶栏新增独立 `本体与预设`（`ontology`）主 Tab，收敛主导航为 `文档工作台 | 本体与预设 | 知识图谱 | API`（隐藏无关「检索问答」入口，保留上游 `RetrievalView` 源码不删）；
  - 新增 `features/OntologyStudio.tsx`，将 `OntologyCatalogDialog.tsx` 与 `OntologyProfileDialog.tsx` 抽出可复用的左右分栏面板 `OntologyCatalogPanel` / `OntologyProfilePanel`（原弹窗仅薄包裹，零重复实现）；
  - `OntologyUploadStatusDialog.tsx` 与 `DocumentManager.tsx`：已衔接任务行新增「打开工作台」按钮，点击直接打开对应文档的 `OntologyReviewDialog`。
- **P1-2 `OntologyReviewDialog` 重构为 4 步引导式工作台 + 原文证据高亮联动**：
  - 顶部新增 4 步可切换步骤条（`1. 任务与分块` → `2. 匹配审核` → `3. 抽取与证据` → `4. 归并与导出`），打开时按文档实际进度智能定位步骤，并显示实时数量徽标；
  - 步骤 2 折叠冗长的原始候选分数表为可展开项，聚焦「确认并下一块 / 跳过并下一块 / 批量操作 / 编辑抽取范围」；
  - 步骤 3 采用左右双栏：右侧 `OntologyExtractionPanel.tsx` 实体/属性/关系卡片均可点击选中，左侧 `HighlightedSource` 按 Unicode 码点精确高亮全部 `evidence.spans` 区间并显示当前高亮标签。
- **P1-3 预设草稿试抽取 & 试抽结果一键转正例/负例**：
  - 后端 `extraction_routes.py` / `extraction_service.py` 新增 `POST /ontology/profiles/trial-draft`（复用 `validate_profile` 与 `selected_schema`，不写库、不发布版本号）；
  - 前端 `OntologyProfilePanel` 支持未保存草稿直接预览提示词或调用模型试抽取，试抽成功后支持「一键转为正例 / 负例」，自动将 M5 `evidence.quote` 转换为严格符合 M3 `ExampleResult` 的 JSON 并加入示例列表。
- **P1-4 融合主键持久化 & 图谱页独立切换历史快照**：
  - 后端 `extraction_registry.py`、`fusion_models.py`、`fusion_routes.py` 新增 SQLite 表 `fusion_identity_rules` 及接口 `POST /ontology/fusion/identity-rules/query`、`PUT /ontology/fusion/identity-rules`（复用 `fusion.validate_identity_rules` 校验）、`GET /ontology/completed-reviews` 与 `POST /ontology/reviews/{review_id}/graph-latest`；
  - `OntologyFusionPanel.tsx` 支持 `defaultExpanded`（步骤 4 默认展开）、打开自动加载已保存的本体默认主键、支持「保存为默认主键」；
  - `GraphViewer.tsx` 左上角新增「图谱源」下拉框，可直接在图谱页切换原生图谱或任意已完成文档的本体快照，并经 `sessionStorage` 在页面刷新后自动恢复上次查看的本体快照。
- **补丁与构建**：生成可审查增量补丁 `patches/0015-p1-workbench.patch`（12 个前端文件，含新增 `OntologyStudio.tsx`），已通过 `tsc --noEmit` 与 `vite build` 写入原生 `lightrag/api/webui`。

### 本轮实际执行的验证与未执行项
- **已执行并通过**：
  - `python -m compileall -q unstruct_to_onto tests` 通过；
  - `npx tsc --noEmit`（TypeScript 6.0.3）0 错误通过；
  - `npm run build`（Vite 8.3.5）构建成功，转换 5375 模块写入 `upstream/lightrag-edp/fixed-pkg/lightrag/lightrag/api/webui`；
  - `git apply --numstat patches/0015-p1-workbench.patch` 通过；
  - `pytest tests/test_patch_chain.py tests/test_p0_logic.py -v`：**6 passed**（含 `0002`→`0015` 真实 Git 补丁链顺序 apply 验证，以及真实 SQLite 下 `save_identity_rules`/`get_identity_rules`/`completed_reviews` 回归）。
- **尚未执行（待 Docker / Pydantic 2 环境验收）**：
  - 新增 FastAPI 契约测试（`tests/test_extraction.py::test_profile_draft_trial_does_not_publish_version`、`tests/test_fusion.py::test_persisted_identity_rules_and_graph_latest` 及 P0 契约用例）因宿主 Pydantic 1.10.26 限制，需在容器内执行全量 pytest；
  - 宿主机 `powershell -ExecutionPolicy Bypass -File .\deploy\windows-local.ps1` 重新构建镜像与真实浏览器/模型联调待执行。

### 尚未完成清单（下次继续入口：P2）
- [x] **P1-1 顶栏与导航重构**
- [x] **P1-2 `OntologyReviewDialog` 改造为 4 步引导式工作台（Stepper）与原文证据高亮**
- [x] **P1-3 预设草稿试抽取 & 一键转正例**
- [x] **P1-4 融合主键持久化 & 图谱快照独立切换**
- [ ] **P2-1 匹配阈值可视化调节 & 标题上下文增强**：前端暴露 `ontology_threshold` / `profile_threshold` 滑块，后端支持可选拼接 `heading_breadcrumb` 参与向量召回（不作为证据）。
- [ ] **P2-2 版本升级辅助迁移 & 审核布局克隆**：本体升版后提供预设 URI 差异迁移草稿生成，以及新建 Review 克隆历史人工分块布局与仍合法决策。
- [ ] **P2-3 错误码中文化与恢复引导** + 可选 LLM 精排与真实模型端到端验收。

### 复用反思
P1 未新增任何独立数据库、消息队列或重复解析/图谱渲染代码；`OntologyStudio` 直接复用从原 Dialog 抽出的面板，`trial-draft` 复用 M3/M5 校验与提示词编译，`identity-rules` 复用 `fusion.validate_identity_rules` 与现有 SQLite 文件，`GraphViewer` 复用现有 Sigma/Graphology 投影通道。

## 2026-12-06 易用性优化 P0（止血与核心卡点修复，P1/P2 待续）

### 本轮已完成（P0）
- **前端范围选择器修复（ontology-platform 语义对齐）**：修复 `OntologyScopeEditor.tsx` 仍使用 `parent_uris?.[0]` 与 `.every()` 的缺陷，对齐后端 `SchemaConstraints`（完整 `parent_uris` + 对称 `equivalent_uris` BFS 继承，以及 `domain_uris` / `range_uris` 的 any-of 语义）；同步扩展 `OntologyFusionPanel.tsx` 的 `Definition` 类型，共享 domain 属性在预设编辑、审核范围编辑与融合主键选择中均正常可见。
- **后端批量审核与一键确认**：新增 `POST /ontology/reviews/{review_id}/batch-action`（支持批量 `confirm` / `skip`，单事务 CAS 校验 revision/lock/profile）与 `POST /ontology/reviews/{review_id}/confirm-auto`（复用自动建议安全规则，一键确认整篇文档所有未修改的有效自动匹配建议，不触碰手工草稿、空块与非原文块）。
- **部分已确认块先行抽取 + 文档摘要接口**：`ExtractBatch` 新增默认 `false` 的 `allow_partial` 字段（保持原有正式门禁向后兼容），前端在整篇文档尚未 100% 审核完时也可对任意已确认块先行试抽验证效果，M6 融合与导出仍强制完整快照门禁；新增 `POST /ontology/documents/summaries`，单次 SQLite 只读事务批量返回文档列表所需的本体审核/抽取/任务/版本过期摘要。
- **批量抽取任务容错**：调整 `JobService.execute` 抽取循环，单块失败时记录 `failed_chunks` 并继续完成其余批次，避免单个块格式错误中断整篇长文档；成功块自动持久化，重试任务仅补跑失败或未完成块。
- **前端高频交互减负（补丁 `patches/0014-p0-usability.patch`）**：
  - `UploadDocumentsDialog.tsx` & `OntologyUploadSelector.tsx`：默认开启「按本体抽取」、默认 `hierarchical_event` 分块、通过 `localStorage` 记住上次上传配置、仅 1 个可用本体时自动预选、增加 4 种匹配模式的中文说明、关闭本体模式时给出明确提示；
  - `OntologyCatalogDialog.tsx`：选择 `.ttl` 文件后自动推断合法 ASCII `ontology_id`；
  - `OntologyReviewDialog.tsx`：新增左侧状态筛选器（全部/待匹配/待确认/已确认/已跳过）、本页全选、批量确认、批量跳过、一键确认全部自动建议、「确认并下一块 / 跳过并下一块」；
  - `OntologyJobPanel.tsx`：后台任务由活动态转为终态时自动回调刷新审核列表；
  - `OntologyExtractionPanel.tsx`：支持对已确认块以 `allow_partial` 先行抽取；
  - `DocumentManager.tsx`：文档列表按页批量展示本体状态徽标（待建审核 / 待审 X/N / 任务执行中 / 抽取失败 / 已抽取 X/N / 可归并导出 / 本体版本已变更 / 普通图谱），关闭审核弹窗自动刷新摘要。
- **前端编译与补丁记录**：生成可审查增量补丁 `patches/0014-p0-usability.patch`（涵盖 9 个前端文件，未在子模块产生未记录修改），已在 `lightrag_webui` 通过 `tsc --noEmit` 与 `vite build`（5374 模块，产物写入原生 `lightrag/api/webui`）。

### 本轮实际执行的验证与未执行项
- **已执行并通过**：
  - `python -m compileall -q unstruct_to_onto tests` 通过；
  - `npx tsc --noEmit`（TypeScript 6.0.3）0 错误通过；
  - `npm run build`（Vite 8.3.5）构建成功，产物写入 `upstream/lightrag-edp/fixed-pkg/lightrag/lightrag/api/webui`；
  - `git apply --numstat patches/0014-p0-usability.patch` 通过；
  - `pytest tests/test_patch_chain.py tests/test_p0_logic.py -v`：**5 passed**（含 0002→0014 真实 Git UI 补丁链顺序 apply 验证，以及真实 SQLite/RDFLib 下 `allow_partial` 门禁与 `document_summaries` 验证）。
- **尚未执行（待 Docker / Pydantic 2 环境验收）**：
  - 新增的 FastAPI 契约测试（`tests/test_reviews.py::test_batch_action_and_confirm_auto`、`tests/test_extraction.py::test_partial_extract_and_document_summaries`、`tests/test_jobs.py::test_extract_job_continues_past_single_chunk_failure`）及全量 141+ 后端测试因宿主 Python 为 Pydantic 1.10.26（缺 `StringConstraints`）未在宿主执行，需在项目 Docker 镜像（Pydantic 2 + FAISS）内运行；
  - 真实容器重启构建（`deploy/windows-local.ps1`）与浏览器端到端验收尚未执行。

### 尚未完成清单（下次继续入口：P1 → P2）
- [ ] **P1-1 顶栏与导航重构**：在 `SiteHeader.tsx` / `App.tsx` 拆出独立「本体与预设」工作页（左右分栏全屏管理，摆脱窄弹窗），可选隐藏/折叠无关「检索问答」Tab；`OntologyUploadStatusDialog.tsx` 增加「直达工作台」跳转。
- [ ] **P1-2 `OntologyReviewDialog` 改造为 4 步引导式工作台（Stepper）**：分步承载「分块与范围 → 匹配审核 → 抽取与原文证据高亮对照 → 归并导出」；实现点击实体/属性/关系卡片自动定位并高亮原文证据区间（基于 `spans`）。
- [ ] **P1-3 预设草稿试抽取 & 一键转正例**：后端新增草稿态试抽取入口（不落库、不发版），前端支持将试抽取结构化结果一键保存为预设正例，摆脱手写 JSON。
- [ ] **P1-4 融合主键持久化 & 图谱快照独立切换**：按 `ontology_id + version` 在 SQLite 持久化默认身份规则；`GraphViewer.tsx` 顶部支持直接下拉加载/切换任意已完成文档的 M6 快照，刷新不丢失。
- [ ] **P2-1 匹配阈值可视化调节 & 标题上下文增强**：前端暴露 `ontology_threshold` / `profile_threshold` 滑块，后端支持可选拼接 `heading_breadcrumb` 参与向量召回（不作为证据）。
- [ ] **P2-2 版本升级辅助迁移 & 审核布局克隆**：本体升版后提供预设 URI 差异迁移草稿生成，以及新建 Review 克隆历史人工分块布局与仍合法决策。
- [ ] **P2-3 错误码中文化与恢复引导** + 可选 LLM 精排与真实模型端到端验收。

### 复用反思
本轮所有新增后端逻辑均复用现有 `ReviewRegistry.save`、M3/M4 校验、`ExtractionRegistry` SQLite 事务和原生 `JobService` 批处理机制，未引入新表、新服务或重复队列；前端继续在原生 `DocumentManager` / `UploadDocumentsDialog` / `Ontology*` 组件上增量扩展并沉淀为补丁 `0014`。

## 2026-12-03 ontology-platform 导出本体兼容

- 取消把同一属性的多个直接 `rdfs:domain` 判为不支持；按 ontology-platform 导出契约解释为“任一适用类”，并在预设校验、示例校验、向量命中依赖扩展及 RDF 三元组转换中保持一致。
- 支持 ontology-platform 导出的多 `rdfs:subClassOf` 与直接 URI `owl:equivalentClass`；完整父类和等价类图参与继承判断，不再只使用 TrustGraph 解析器保留的第一个标量值。
- 保留所有原始 URI 列表并加入索引文本及依赖补全，避免共享属性只对第一个类可见。
- 注册表启动时会从已保存的原始 TTL 自动重建旧版派生 schema；现有本体无需删除或重新上传。相同版本再次上传也会刷新派生 schema。
- 对当前数据库活动本体实测：5 个类，`description`、`model`、`operationalStatus`、`serialNumber` 的共享 domain 均解析成功，`matchable=true`、issues 为空。
- 验证：`compileall` 通过；新增核心回归 3 项通过。两项 FastAPI 端到端用例在宿主 Python 因其 Pydantic 1.x 缺少 `StringConstraints` 无法启动，需在项目 Docker 镜像的 Pydantic 2 环境执行。

## 2026-12-03 Windows 本地部署续作

- 第二次真实构建确认旧离线基础镜像已包含 FastAPI、FAISS、NumPy，但缺少 `rdflib`。从 `2nine` 既有 Python 环境仅提取未修改的纯 Python 第三方包 RDFLib 7.6.0、PyParsing 3.3.3 及匹配的 `dist-info` 元数据到 `vendor/python`，补齐 BSD-3-Clause/MIT 许可证和第三方声明；未复制任何 GPTONTO 业务代码，也不执行联网安装。本地离线导入已验证 `rdflib 7.6.0`/`pyparsing 3.3.3`，Docker 构建门禁现校验 RDFLib 精确版本及全部关键导入。
- 首次真实构建确认复用的 `lightrag-base:latest` 是旧版 system-Python 镜像：`PATH` 使用 `/usr/local/bin`，历史构建通过 `pip install .[api,offline]` 安装依赖，不存在新版 `/app/.venv`。已将离线依赖门禁改为镜像实际的 `python`，保留 FastAPI/FAISS/NumPy/RDFLib/LightRAG/集成包导入检查；首次构建仅因此路径错误失败，尚未启动服务。
- 复用 `D:\Code\2nine\lightrag-edp` 中与目标源码锁文件一致的 LightRAG WebUI 依赖树；补丁后的前端已通过 Vite 构建，共转换 5374 个模块，产物写入原生 `lightrag/api/webui`。
- 找到可复用离线镜像 `D:\Code\2nine\lightrag-edp\fixed-pkg\images\lightrag-base_latest.tar`（镜像标签 `lightrag-base:latest`），以及 `D:\Code\2nine\trustgraph\deployment` 下的既有 Ollama/TrustGraph 配置。
- 新增 `deploy/Dockerfile.windows-local`、`deploy/docker-compose.windows-local.yml`、`deploy/windows-local.env` 与 `deploy/windows-local.ps1`。本地配置固定使用 Ollama `qwen3:8b`、`bge-m3:latest`，关闭 rerank，绑定 `127.0.0.1:9623`，不联网下载依赖。
- 新增 `.dockerignore`，排除两个上游仓库的无关内容、离线镜像、压缩包、虚拟环境和 382 MB 前端依赖树；镜像仅复制已经构建好的原生 WebUI 与运行源码。
- 已验证 PowerShell 语法与 Compose 渲染结果。当前托管执行环境无权访问 Docker named pipe 与本机 `11434` 端口，虽然宿主机服务和管道均存在，因此未把容器启动记为通过。需在用户普通终端运行 `powershell -ExecutionPolicy Bypass -File .\deploy\windows-local.ps1` 完成镜像加载、构建、启动与健康检查。
- 后端成功收集 138 项测试，但未记为通过：当前托管执行环境中的 `asyncio.run()` 连最小 `asyncio.sleep(0)` 都会挂起。最近一次权威仓库 CI 仍为 138 passed；仍需真实容器 smoke 验收。

## 2026-12-01 / M0 源码基线

- 目标仓库初始化。采用 Git submodule 固定完整上游源码，保留原历史、许可证、测试、页面，不复制/改写已有算法。
- LightRAG：Wavelet010/lightrag-edp @ `47f67ae9dd9c20542e4fb772cf8779b953c25c3a`（用户指定）；项目实际根目录 `fixed-pkg/lightrag`。
- TrustGraph：trustgraph-ai/trustgraph @ `62dc5b9a62d55253205c8dffc9fdf2e3ca75d9b3`（用户未填 URL/commit，按前序方案选官方仓库 master 的当前提交）。
- 已通过 GitHub API 读取上述 commit 和递归树（LightRAG 888 项，TrustGraph 2349 项，无截断）。本地执行 `git ls-remote` 失败：环境无法解析 github.com；没有本地完整 checkout，不声称编译、运行或通过测试。
- 两个上游均保留自身许可证；LightRAG 的 MIT 在 `fixed-pkg/lightrag/docs/LICENSE`，TrustGraph 的 Apache-2.0 在 `LICENSE`。未引入 GPTONTO。

## 已核对的复用入口

路径以相应子模块根目录为基准。

| 功能 | 原代码/符号 | 决策 |
|---|---|---|
| 分块 | `fixed-pkg/lightrag/lightrag/chunker/__init__.py`、`chunking_by_fixed_token`、`chunking_by_recursive_character`、`chunking_by_semantic_vector`、`chunking_by_paragraph_semantic` | F/R/V/P 原样复用 |
| 结构分块 | `fixed-pkg/lightrag/lightrag/edp/chunk_strategy_s.py` 的 `chunking_by_structure` | 已有 S，先评估而非重复开发 H |
| 解析与分块调度 | `fixed-pkg/lightrag/lightrag/parser/`、`pipeline.py` 约 2205–2740 行 | 原流程负责解析、分块、Token 上限和 F/R/V sidecar backfill；后续在已有分块输出处接入，不另造解析器 |
| 页面 | `fixed-pkg/lightrag/lightrag_webui/src/features/DocumentManager.tsx`、`components/documents/UploadDocumentsDialog.tsx`、`PipelineStatusDialog.tsx` | 复用组件；不要重写上传及进度页面 |
| TTL 转换 | `trustgraph-cli/trustgraph/cli/put_ontology.py::to_jsonld` | 原有 RDFLib 转换可直接复用 |
| 本体解析 | `trustgraph-flow/trustgraph/ontology/service.py::OntologyParser.parse_jsonld` | 新版官方 parser 已支持 JSON-LD，优先使用；注意 local name 冲突、单父类/单 domain/range 限制 |
| 本体选择 | `trustgraph-flow/trustgraph/extract/kg/ontology/ontology_selector.py`、`ontology_embedder.py`、`vector_store.py`；另有 `trustgraph/ontology/service.py` | 先核查当前抽取调用链再选定同一套契约，不另造相似度算法 |
| 证据 | `trustgraph-base/trustgraph/provenance/` | 复用已有 PROV 工具，增加事实级文本定位 |

## 未完成与继续顺序

- [ ] M1 原版 LightRAG 分块接入、测试；保留 heading/sidecar、S；接入分块阶段停点，不先调用默认开放抽取。
- [x] M2 TTL 本体后端管理、解析兼容性、索引、候选 API 及适配层回归；实际模型、持久化候选审核和 UI 待后续。
- [x] M3 预设后端：本体版本/URI、类级属性、关系、正负例、历史及匹配预览；真实 LLM 试抽取、人工选择和 UI 待 M4/M5/M7。
- [x] M4 双路匹配/持久化审核后端、适配回归；首个实际 UI 补丁已接入，完整私有前端构建、实际模型及自动免审仍待验收。
- [x] M5 TrustGraph 抽取适配、冻结配置、Few-shot、结构化输出、逐事实证据、试抽取及结果版本；真实 LLM/完整前端验收待做。
- [x] M6 当前事实归并、冲突与证据融合、JSON/TTL 导出及实际 UI 补丁；单 review 后端回归通过，完整前端/跨文档治理待做。
- [ ] M7 扩展原 UI，真实模型、离线部署和端到端回归。

## 自查

本阶段未自写算法或页面。没有为了展示进度创建空实现。子模块只是复用基线，不等于完成运行态集成；后续应确定最小依赖闭包，避免安装 TrustGraph 全部服务作为生产方案。

## M1 / 原分块输出接入（代码已实现，集成验收待做）

- 新发现上游 document_routes.py::pipeline_enqueue_file 支持 skip_graph=true 转为 !，pipeline.py 2743 起原生跳过开放抽取；UploadDocumentsDialog.tsx 已有 checkbox、API 已传 skip_graph。没有自写分块或上传界面。
- 新增 unstruct_to_onto/chunks.py：从原 doc_status/text_chunks 读取分块列表，保留来源、分页，拒绝未完成、非 skip_kg、缺失/不归属和读取期间版本变化的记录。
- 新增 routes.py 及最小 server 注册补丁，复用 combined_auth 和原 FastAPI 服务。scripts/serve.sh 复用原服务入口；非 Docker 端到端部署。
- 新增 tests/test_chunks.py：本地 10 passed，含真实 FastAPI TestClient 和模拟 storage；没有完整上游依赖，真实 parser、server、向量存储及页面未运行。详见 docs/M1-chunk-bridge.md。
- M1 状态：读取模块实现并单测通过；原版上传到新增接口的真实联调仍未验收。下一步先运行上述手动验收，再开始 M2；无需新写分块算法。尚不实现 H，先测试上游 S 与 P。

## M2a / 本体解析和版本登记（核心代码）

- 已确认新版抽取器 `extract.py::_select_ontology_subset` 调用 ontology service，优先复用 service.py 的 parser，不混用旧 ontology_loader。
- 原版 TrustGraph TTL→JSON-LD 与本体 parser 原样提取为轻依赖模块，固定来源并保留 Apache-2.0 许可证；新增生成检查脚本。
- 新增兼容性检查及持久化版本登记（SQLite，每 workspace 独立；原始 TTL、schema、版本、激活状态）。不重写解析算法或复制文档存储。
- M2a 尚需接入原 FastAPI 路由并运行测试；M2b 向量索引、候选展示接口尚未实现。本阶段尚未真实联调上游服务。

## M2b / 本体 CRUD 与实际向量匹配接入（代码实现，测试待执行）

- M2a 补充稳定的相对 IRI base；原 TTL 仍按原字节保存。
- API：/ontology/schemas 上传、查看、历史版本、原 TTL 下载、停用；复用已有 combined_auth。
- 提取 TrustGraph service.py 原 `_embed_ontology`、`_element_text`、`_resolve_dependencies` 和原 FAISS vector_store；使用 LightRAG 已配置 embedding_func（document/query context），不重写向量检索。按本体版本缓存，部分失败不发布；分组避免跨文件 local name 覆盖。
- /ontology/documents/{doc_id}/chunks/{chunk_id}/match 读取原 M1 文本块、用户选中的当前本体版本，返回原始 TopK cosine 分数、向量化文本、阈值及自动扩展子集；低分无匹配时不静默使用全部本体。匹配期间校验源版本变化。
- 尚未执行 M2 测试；接下来加入回归测试和 CI，验证源文件一致性、真实 FAISS（本地缺 faiss）、注册及匹配契约。无 UI 或预设实现，未声称完整联调。

## M2 / 测试与交付补充

- 增加 tests/test_ontology.py：真实 parser/SQLite/FastAPI 验证、真实 FAISS + 可控向量（非真实 Embedding 模型）验证、范围隔离、失败不缓存、无匹配不回退、相对 IRI。
- 增加 GitHub Actions 测试：检出固定子模块，检查生成源码与原版一致，安装最小依赖、执行 adapter 测试。本地仍无法访问 GitHub，且无 faiss；此处不声称测试已通过，见 Actions 实际结果与后续记录。
- 本体版本存储采用 SQLite 是因为原 LightRAG KV 没有原子版本事务；未复制文档或图谱，也未部署新服务。生成的上游代码没有重新实现；兼容性检查、生命周期管理、原始分数展示是原版缺失的整合边界。
- 下一步：先完成 M1 真实联调和 M2 测试验收，再进行 M3 预设持久化与校验，复用 M2 schema URI 和版本；M4 实现匹配记录/人工选择，M5 才接入正式抽取。当前不应把 M2 匹配输出当作最终图谱。

## M2 / 第一轮实际验证及复用自查

- 本地检出限制仍存在（DNS，缺 faiss）；手工将远程已提交的适配层源文件与测试复制到本地，逐个核对 git blob SHA 后执行 `python -m pytest -q`：20 passed, 3 skipped（FAISS 相关），实际 RDFLib/SQLite/FastAPI 测试通过；未执行真实上游及 Embedding 模型。
- 首次 CI [46797388820](https://github.com/Wavelet010/unstructToOnto/actions/runs/46797388820) 在 checkout 阶段失败，私有 lightrag-edp clone Repository not found，pytest 尚未执行。已拆分 CI，不使用默认 token 检出私有 LightRAG，未修改权限；TrustGraph 源码一致性另行检查。
- 自查发现索引重复读取原 TTL 并解析属于无用工作：改为恢复已持久化的原版 dataclass；只读取 active version 做变化检查。新增回归用例，待本轮最终测试记录。

## M2 / 本轮最终交付（适配层验收通过）

- 验证 commit：`96616b7213ac71eb01af4a7b279e1fda2d71b5af`；[CI 46798037884](https://github.com/Wavelet010/unstructToOnto/actions/runs/46798037884) 的 adapter-tests、trustgraph-source-check 均成功。实际检出 TrustGraph 固定版本并逐字节检查生成源码；真实 FAISS CPU 1.16.0 和 RDFLib 7.6.0 环境执行 25 passed（41 warnings），模型向量为受控测试输入。
- 本地最后一轮执行 22 passed、3 skipped（无 FAISS）；变更源文件及测试的本地 git blob SHA 与远端完全一致。
- M2 本体管理/解析/版本登记/候选匹配的后端功能及适配层回归验收完成。新增样例 `examples/device.ttl` 和手动联调命令，见 docs/M2-ontology.md。
- 仍未完成：M1 私有 LightRAG 真实上传、分块、服务启动及真实模型联调；M2 图形页面、持久化匹配审核、索引持久化与后台任务、复杂 OWL 公理及跨文件引用；M3～M7 尚未构建。M2 的原版依赖扩展仅一次，不是完整 OWL 推理。
- 下一轮从 M3 开始：预设以 M2 已登记的本体 ID + 版本 + 完整元素 URI 为基准，先实现可保存/更新/停用/历史的预设配置及示例验证，再接入 M4 双路召回和人工确认；复用已实现的本体登记及 EmbeddingFunc/TrustGraph 向量检索，禁止重新写解析、向量匹配或 UI 基础组件。需要在具有私有 LightRAG 仓库权限的机器补做 M1/M2 真实服务验收。

## M3a / 预设模型、校验与版本登记

- 核对原 LightRAG `edp/profile_manager.py` 管理 YAML 解析配置，不是业务抽取预设；TrustGraph `prompt/template/service.py` 管理提示模板执行，不能代替版本化抽取范围。
- 新增 profile_models/profile_validation/profile_registry：按本体 ID+版本+完整 URI 指定类、按类属性、关系，保存匹配/抽取/排除规则、正负例及证据。沿用 M2 的 SQLite 连接与本体登记（同一事务），版本不可变，停用不删历史，绑定过期时禁止自动采用。
- 复用 TrustGraph TripleConverter 原始类继承匹配方法（生成源码一致性检查）；RDFLib 负责字面量类型。新增的仅是用户 allowlist、示例引用、证据与版本检查；无新解析器、无新数据库服务。实际模型试抽取留 M5。
- 当前核心代码已实现，API/向量候选及回归测试尚待完成，本次提交未声称通过测试。

## M3b / 预设 API 与向量候选

- 预设创建/修改、详情、历史、复制、停用、冻结 schema 预览、文本匹配 API 接入原认证路由。预览不是正式 LLM 抽取。
- 原 M2 OntologyIndex 实例共享；预设匹配复用已授权本体索引及 LightRAG EmbeddingAdapter / TrustGraph FAISS，文本 query 只编码一次。独立向量仅为新增预设描述与正向示例。40% 描述、40% 示例、20% 本体范围，缺失示例时权重归一化；均保留实际分数。负例与排除规则作为抽取/后续判断提示，不作为正向召回；未实现 LLM 判断。
- 自动匹配仅候选，无隐式确认。多本体全部版本必须符合授权范围；匹配中校验版本变化。M4 将把本接口能力接入真实文本块并持久化人工选择，M5 接入试抽取。本阶段暂无 UI。
- 本次尚未完成回归，下一提交补测试与可执行示例。

## M3 / 回归测试提交

- 新增 tests/test_profiles.py、examples/inspection-profile.json、docs/M3-profiles.md；预设例子明确需要替换实际本体版本。
- 回归覆盖版本及历史、复制、停用、持久化、非法类/属性/关系/证据/数据类型、过期绑定、真实 FAISS 分数及共享 M2 缓存、失败重试。待 CI 实际运行，不预报通过。

## M3 / 首次 CI 修正

- [CI 46799535918](https://github.com/Wavelet010/unstructToOnto/actions/runs/46799535918)：TrustGraph 生成源码检查通过；适配层 35 passed、5 failed。失败均为 RDFLib 对 Python 数值构造的 typed Literal 未设置 ill_typed；改为以明确词法形式调用 RDFLib 验证（decimal 不使用指数形式）。
- 逐项非法示例测试现在检查具体错误原因，避免其他错误造成假通过；新增中文交付样例、继承/多本体授权及类型边界测试。匹配不再读原始 TTL blob。待修正后 CI 结果。

## M3 / 本轮最终交付（适配层验收通过）

- 验证 commit：`c0a36da5488decb1673ba3befd89dc90dd39707c`；[GitHub Actions 46799658766](https://github.com/Wavelet010/unstructToOnto/actions/runs/46799658766) 的 adapter-tests、trustgraph-source-check 均成功。日志记录 **43 passed, 81 warnings in 2.20s**，无失败/跳过。包含 M1/M2 原 25 项及 M3 新 18 项；真实 FAISS、RDFLib、SQLite、FastAPI；Embedding 输入为确定性测试向量而非实际模型。生成的 TrustGraph 继承约束方法与固定源码逐字节检查通过。
- 已交付：预设 CRUD、复制、停用、历史版本、授权本体 scope 与类级属性/关系校验、正负例/证据/类型校验、冻结范围预览、真实向量分项排名和阈值结果。中文示例 JSON 已实际经 API 验证。
- 复用反思：未重复编写继承判断/TTL parser/余弦相似度/Embedding 调度；复用原 M2 SQLite 与本体 FAISS cache，仅新增业务特有预设索引及加权排名。匹配时只读取有效 schema/version，不重复读取 TTL 或解析；同一预设范围内 query embedding 只调用一次。未制作占位 UI 或虚假抽取结果。
- 限制：本体版本仍为 M2 支持的简单 OWL 子集；示例证据检查仅原文包含与结构合法性，不证明事实语义蕴含。预设保存即发布，无独立草稿；expand、排除规则、负例的运行态决策留 M4/M5；实际模型试抽取与前端尚未实现。预设索引进程内缓存最多 4 组，单次最多 128 个 eligible presets；较大范围的精确检索与长文本 token 预算仍需实测。权重及阈值尚未用真实语料校准。原 M1 私有 LightRAG 服务/真实模型联调仍待具备权限的环境完成。
- 下次从 M4 开始：读取 M1 原文分块与 revision，复用 M2 `OntologyIndex`、M3 `ProfileIndex` 及 `ProfileRegistry`。应把双路候选作为同一匹配任务保存，避免 M2/M3 分别重复 query embedding；候选原始分数、人工最终配置、锁定状态独立记录，支持手动从全部 eligible profiles 选择（不受 TopK 限制）、批量应用、恢复自动、跳过，按本体版本及文档 revision 校验，变更时只使受影响块失效；严格 scope 不自动扩展，expand 仅在授权范围内扩展。再进入 M5 原 TrustGraph prompt/JSONL parser 与 LLM 抽取，复用当前预设示例及规则；不得重新实现已有页面基础组件或另建分块流程。

## M4a / 原始方案审查与复用改造

- 新增 docs/PLAN-AUDIT-M4.md：逐项核对最初方案与真实实现；整体路线一致，UI/实际模型/完整抽取/证据输出等均未完成，不能算完整平台。
- 将 M2/M3 的匹配入口改为可共享 query 与 ontology store，统一 M3 ProfileRegistry/ProfileIndex 实例；抽出既有 allowlist/示例校验供审核模块直接使用，不重复实现。
- 下一提交实现持久化审核、人工选择及冻结配置；本次尚未运行新增回归。

## M4b / 审核数据契约与持久化

- 新增 review_models/review_scope/review_registry：一次审核任务绑定文档 revision、原分块 ID、本体版本及匹配参数；SQLite 保存候选、建议、人工最终配置、独立 revision/锁。复用 M3 类级范围及示例校验，自动范围仅从 M2 实际子集生成，父类上下文不授权新实例。预设编辑时不兼容示例显式排除。
- 严格预设不自动扩展；expand 仅合并授权本体自动候选范围。无匹配不隐式全本体。还需完成服务/API、回归与实际联调。

## M4c / 审核任务 API

- 复用 M1 的读取校验，抽出任意 ID 批量读取入口（不复制分块存储）；M4 记录原始文档 revision、块来源 fingerprint。双路匹配同批 query 只计算一次，复用 M2/M3 原索引，先保存候选/建议，人工确认才可读取 final。
- 支持 hybrid/ontology/profile/fixed 模式；手选任何授权有效预设，不依赖 TopK；自定义范围、恢复自动、跳过、确认、锁定/解锁、批量应用预设。独立块 revision，批量 CAS 事务，源变化拒绝，锁保护；已确认配置不能被自动重匹配覆盖。旧 profile 版本不改写已确认配置。
- API 继承原认证；尚未进行 M4 回归及原 LightRAG 页面/服务真实联调。M5 只能读取 final 并复核来源，不能重新匹配覆盖。

## M4d / 回归与审查补充

- 原 LightRAG utils_pipeline.py 已实现文档前缀/顺序 chunk ID，不需另写 ID 生成器。保留 M1 的归属校验。
- 手工动作与 final 不再读取所有有效预设（仅匹配时才读取 eligible 列表）；本体停用映射为冲突而非继续抽取。新增 tests/test_reviews.py，覆盖实际 FAISS、同批只一次 query、锁、revision、手选、batch、源和版本失效、strict/expand/fixed、无命中、异常；docs/M4-review.md 说明 API 和遗留风险。待实际 CI 结果。

## M4e / 回归通过及首个真实 UI 入口

- [CI 46801062870](https://github.com/Wavelet010/unstructToOnto/actions/runs/46801062870) 验证 `78525fa722eba9e35b1a7ea0fa35ad165df7cfc9`：52 passed, 103 warnings in 3.88s，adapter-tests、trustgraph-source-check 均成功。真实 FAISS/RDFLib/SQLite/FastAPI；使用可控测试向量和模拟原存储契约。
- 为避免原方案界面长期推迟，新增 patches/0002-review-ui.patch，扩展原 DocumentManager 而非重写，复用原组件与认证 Axios。真实 API 驱动审核；不是 mock 页面。仅有源代码/补丁，未检出完整私有 LightRAG 前端，不声称编译/页面验收。仍需 M2/M3 管理 UI，M7 完整上传/图谱/部署联调。

## M4f / 单块匹配方式修正

- UI 补丁 commit 1f0a93ef6bc373e5659faa319bbeff8e380719e6 的 [CI 46801490298](https://github.com/Wavelet010/unstructToOnto/actions/runs/46801490298) 双任务通过，52 passed；git apply --numstat 两个补丁通过（仅格式检查，非实际前端编译）。
- 按原方案补充单块直接切换采用本体候选或推荐预设，不重新向量化；保留任务默认建议、候选原分数和手动锁。新增回归用例，最终 CI 待核对。

## M4 / 本轮最终交付

- 最终验证代码 `4cec369b3a1869b267548c5f3c00be6dfc05f8f6`；[CI 46801672204](https://github.com/Wavelet010/unstructToOnto/actions/runs/46801672204)：adapter-tests、trustgraph-source-check 均通过，**53 passed, 105 warnings in 4.03s**（M1–M3 原43项 + M4新10项，零失败/跳过）。两个 git patch 的 numstat 通过；通过 GitHub API 获取固定 LightRAG 原始文件，逐行核对 0002 全部4个 hunk 的旧上下文与行数完全匹配（不是完整 git checkout/apply 或前端编译）。
- 交付：原方案逐项审计、复用 M1 原分块、M2/M3 共享 query/FAISS、本体+预设候选、任务及每块持久化、手选所有授权预设、strict/expand、直接采用两路候选、范围编辑、批量、CAS/锁/确认、跳过及冻结配置；原 DocumentManager 增加真实 API 驱动审核弹窗，复用原 Axios/原 UI 组件。没有重写解析、检索、继承校验、文档管理。
- 限制：模型测试为可控向量，原存储为契约模拟，真实私有 LightRAG 整体服务及前端没有完成 checkout/build。M4 需通过 M2/M3 API 先配置本体和预设；上传窗口模式设置、全自动免审、后台任务及实时进度、专用分块拆分/合并/修改、LLM 精排、正式提示词预览/试抽取仍未完成。M4 目前以原 content 匹配，标题/原 embedding_text 的选择与模型 token 预算需实测；不是证据提取。不同 scope 仍可能重复建索引，源文档存储与 SQLite 不能原子提交；M5 写事实前必须校验 source/revision。
- 下一轮 M5：先核对 TrustGraph extract.py、原 extract-with-ontologies prompt/JSONL parser、TripleConverter/entity_normalizer 与 provenance，复用而非自写整套抽取。用 M4 ReviewService.final 提供已确认快照，支持逐块确认/跳过，正式任务必须先验证所选审核任务的文档、scope 及全部待抽块就绪；不在正式抽取中重新匹配。以冻结完整 URI、允许类型/类级属性/关系、祖先上下文、预设业务/排除规则及有效正负例构建提示；同名跨本体必须隔离，示例不得成为正式事实。原始 TrustGraph JSONL 无证据字段，应扩展最小契约，逐实体/属性/关系保存可定位原文证据并区分来源/非原文。使用 LightRAG 已有 LLM 调度，模型错误不得静默空结果；记录抽取状态、review_id/chunk_id/assignment revision/source fingerprint，重抽结果与旧版本隔离，M6 归并/替换。新增试抽取与真实提示词预览，仍需实际模型/前端验收。

## M5a / 正式抽取核心与证据契约

- 核对固定 TrustGraph extract.py 使用 build_extraction_variables → prompt-request → parse_extraction_response → TripleConverter；原 PromptManager.parse_jsonl 可跳坏行，原 extract_with_simplified_format 吞异常为空。直接复用原变量构建、JSONL 解码、simplified_parser 及 entity_normalizer；新增严格结束标记与逐事实校验，不使用吞错的 transport。原运行态 extract-with-ontologies 模板正文未在固定仓库找到，按原 JSONL 技术规范扩展本地系统提示，不冒称复制完整模板。
- 冻结 M4 类级范围、完整 URI、每个本体 ID、业务规则、正负例；实例局部 ID 独立，禁止归一化名称直接当唯一身份。兼容示例按已保存命中排序（手选无命中时确定性选取），最多3个，token预算超限不裁剪原文/本体。
- 复用 M3 validate_selection/validate_examples 和 TrustGraph 继承判断；保留原始 scalar 类型而非原转换器的字符串投影。证据在 LightRAG 持久化 parsed chunk content 中逐字定位，保存全部匹配区间，不能冒充原文件字节/页码；拒绝生成型图/表/公式独立描述块。RDF/PROV-O 投影留 M6，不能因此省略事实证据。
- 本次核心代码已提交，模型接口、持久化任务及测试待接入。

## M5b / 模型适配、正式抽取 API 与尝试历史

- 核对 LightRAG `llm_roles.py::role_llm_funcs` 是已包裹的队列模型映射，原 operate.py 使用 extract 角色；M5 直接调用该 role（非未包装的 llm_model_func），复用其限流、超时、provider、配置。独立抽取结果缓存只在合法响应后复用，不把坏输出当作成功。
- 原 MAX_EXTRACT_INPUT_TOKENS 默认20480，已对齐；有 tokenizer 时按实际 token 预算保留原文及完整冻结范围，超限显式拒绝，few-shot 可省略并记录。
- 试抽取、提示词预览、全审核完成前禁止正式抽取、每次最多8块，按实际模型完成分别持久化。SQLite 原事务登记 running/succeeded/failed/skipped/stale/abandoned，审核 revision CAS、source/ontology 二次校验，显式重试、历史保留、同一块不能并行运行。当前结果仅选当前决策对应的成功/跳过；锁状态不改变事实 key。明确放弃残留 running 可释放预留但不能强行取消模型调用。
- M5 尚待回归；无常驻后台 worker，不声称完整任务进度或真实模型验收。

## M5c / 回归测试与契约文档

- 新增 tests/test_extraction.py，检查实际发送提示词、原 JSONL parser、类型及逐事实证据、合法空/截断/幻觉字段/坏证据、独立试抽取、模型失败及重试、审核门槛、版本和源变化、局部结果失效、token 限制和生成型内容拒绝；待实际 CI。
- 统一源字符上限32000，在模型调用前拒绝；对齐原模型角色身份变化检查，避免运行中更换配置。docs/M5-extraction.md 记录真实输入输出及限制。

## M5d / 首轮实际 CI 与进度及缓存自查

- [CI 46803082303](https://github.com/Wavelet010/unstructToOnto/actions/runs/46803082303) 验证 `aedeaa13fa2ca8f0821f86a84d4d0e3229d05093`：73 passed, 145 warnings in 6.04s；TrustGraph 源码一致性及补丁格式检查均通过。实际原 parser/SQLite/RDFLib/FastAPI + 可控模型输出，不是模型语义效果验收。
- 自查修复：仅可复用当前决定最新成功结果，避免 A→B→A 模型切换返回与当前查询不一致的旧尝试。状态接口增加当前成功数、未完成数、运行数及最新失败数；强制重抽失败不破坏旧成功。补充放弃迟到响应、审核 revision CAS 及模型切换测试，待最终 CI。

## M5e / 实际 UI 入口

新增 patches/0003-extraction-ui.patch（在原 0002 之上，不改旧补丁）：在原审核 Dialog 接入真实提示词、进度、单块/批量抽取、强制重抽、当前事实与证据、历史详情和放弃。复用现有认证 Axios/Button/Table/Dialog；未复制文档管理。逐行验证新补丁旧上下文来自 0002 生成源码；完整私有前端构建与真实模型联调尚未执行。CI 增加全补丁格式检查。

## M5f / 补丁链自查

- [CI 46803454202](https://github.com/Wavelet010/unstructToOnto/actions/runs/46803454202) 含 M5 UI 补丁的代码 `4e238602447e70303c1843382d0b4fd7e874339c`：76 passed, 151 warnings in 5.50s，源码及三个补丁格式检查通过。
- 发现旧启动脚本逐个反向检查在 0003 修改 0002 新文件时无法可靠重复启动。改为临时目录重建固定基线的补丁涉及文件、识别已应用完整前缀，仅应用缺失后缀；拒绝未知本地改动，不重置仓库/数据。新增三个真实 git 临时仓库回归，待 CI。

## M5 / 本轮最终交付

- 最终验证代码 `56f29d2a4256f73ee0975c65d85ba2de75a8c9e2`；[CI 46803655359](https://github.com/Wavelet010/unstructToOnto/actions/runs/46803655359)：两个 job 均成功，**79 passed, 151 warnings in 8.62s**（M1–M4 原53项，M5新增23项抽取测试和3项真实Git补丁链测试）。TrustGraph 生成源码逐字节一致性与三个 LightRAG patch 格式检查均通过。真实 FAISS/RDFLib/SQLite/FastAPI、原 TrustGraph parser；模型为受控响应，原 LightRAG 存储/角色调用为契约测试，不是实际模型抽取效果。0003 旧上下文按 0002 生成文件逐行核对；私有 LightRAG 未完整 checkout/build。
- 交付：冻结范围/业务提示/正负例、实际 prompt 预览、隔离 profile 试抽取、LightRAG 已包装 extract role 调用、严格 JSONL end 校验、完整 URI/局部实例 ID/类型化属性/关系、逐实体/属性/关系原文引用及全部块内字符区间、运行历史与状态、局部强制重抽、版本和来源 CAS；原 M4 Dialog 增加 M5 实际操作面板。补丁链重复启动及增量升级不覆盖本地修改。
- 复用自查：原 TrustGraph 变量构建/JSONL 解码/simplified_parser/normalize_entity_name 及 M3 继承约束、原 LightRAG 队列化角色/tokenizer/native chunks。未重新写分块、索引、模型队列或原文档页面。没有重复存储源文档；例子仅作为提示、不参与正式事实；不将同名或规范化名字直接当全局唯一实例。未定位固定仓库完整运行态模板正文，新提示词为原文档 JSONL 契约的证据扩展；不能声称原样复用完整抽取器/转换器。RDF/PROV-O 投影留 M6，原 TripleConverter 的字符串值、丢证据与身份碰撞不能直接照搬。
- 当前限制：正式抽取须文档审核全完成，每请求最多8块，使用原队列处理而非常驻后台任务；状态统计基于记录，不是实时原文扫描。源文本超过32000字符或冻结范围/原文超过token预算显式拒绝。生成型图/表/公式独立描述不作为原始文本证据；解析文本块偏移和原 sidecar 不能当原文件字节/页码。证据存在不证明语义蕴含，中文实际准确率、输出截断处理有效性仍需真实模型评测。缓存按当前决策、prompt hash、角色模型名称/绑定及契约版本，实际同名模型或 provider 参数变更须 force；provider 自身缓存取决于其配置。尚未实现正式跨块/跨文档归并、最终 JSON/TTL 导出、完整预设/本体管理页面、自动免审、完整后台任务和私有 LightRAG 服务/前端/离线部署验收。
- M6 接续要求：只通过 ExtractionRegistry.current / ExtractionService.current_page 读取所选 review_id 当前有效尝试，不遍历历史为有效事实；完整导出前检查文档 revision、各块 source_fingerprint、确认/跳过状态与当前成功/跳过完整性，禁止将未完成/失败标成完整图谱。跨块实体归并以明确身份字段+本体类型/URI/来源为依据，名称相同或 normalize_name 碰撞不应盲目合并；保留待人工消歧、属性冲突和每条事实全部证据。沿用原 TrustGraph RDF转换器中可安全复用的逻辑、RDFLib 类型及 PROV-O 来源结构；不得把属性值一律变字符串或丢掉原 URI/证据。按当前有效尝试构建结果，局部重抽只替换受影响的贡献，历史保留，防止旧事实残留；需要一致性快照，避免导出过程中版本变化。先完成 JSON 标准导出及证据，后做 TTL/图谱投影，不在 M6 重写抽取器/分块/匹配/队列。随后 M7 优先复用原 UI 与实际部署、模型联调。

## M6a / 归并核心与完整性快照

- 审查原 LightRAG operate.py::_merge_nodes_then_upsert 按实体名称查找、_merge_edges_then_upsert 按两端查找且跳过自环，原图谱摘要/来源限额不适合严格 URI、多谓词有向关系和完整事实证据。不能将该合并算法作为本体事实仓库，继续复用原文档/分块及现有 M4/M5 结果读取。
- 抽出原 M5 current 的事务内部读取供完整导出复用，整 review 单一 SQLite 快照，确认块必须有当前成功结果，人工 skip 可不调用模型，拒绝 running；不读取旧历史事实。
- 新增显式版本绑定身份规则（本体ID/版本/类型URI/一个或多个属性URI）；复用 M3 SchemaConstraints、by_uri、校验及 TrustGraph normalize_entity_name（仅提示消歧，不自动合并）。无明确规则、缺失/冲突键、非原文值均独立，保留局部实例、候选与证据。属性按类型/值/单位保留多值，关系按有向谓词和端点去重，功能关系冲突单列。当前仅单 review/单文档归并，不跨文档自动合并。尚待服务/导出/测试。

## M6b / 完整快照导出与原转换器复用

- 接入原 M5 current 事务、M4 native source 校验，100块分页读取后单 SQLite 快照；序列化后再次校验所有来源与完整 manifest（包含最新成功 attempt ID、审核 revision、decision key），运行中的重抽拒绝导出。两存储无共同事务，仍为乐观一致性而非强原子跨库。
- 新增 POST fusion 与 export?format=json|ttl；复用原认证。标准 JSON 返回实例/属性/关系/证据、覆盖范围、冲突、来源与 contribution manifest。原 TrustGraph TripleConverter 类体、Term/Triple、provenance namespaces/document_triples 原样隔离复用，供应 M6 已解析身份 registry，RDFLib 保留真实 literal datatype。普通 Turtle 用 RDF Statement + PROV-O 证据链接代替仅 RDF-star 格式；不会把单位不同的事实证据合并。未注入原无类型普通图谱存储，避免谓词/方向丢失。尚待回归及界面。

## M6c / 回归、预览一致性及契约

- 增加预览 snapshot_id 校验，防止下载时无提示切换结果；身份规则排序稳定化。新增 tests/test_fusion.py，实际 API/SQLite/原 parser/RDFLib 验证身份归并、多值、多个谓词、全部证据、同名不合并、功能关系冲突、局部重抽替换、skip、版本/来源变化、running 门槛、TTL 解析；待实际 CI。docs/M6-fusion.md 记录格式、保守策略及边界。

## M6d / 原审核界面接入

新增顺序补丁 0004-fusion-ui.patch：文档级实际归并预览、身份字段选择、覆盖与冲突统计、分页实体/属性/关系及证据、快照一致性下载 JSON/TTL。复用现有 UI/认证；未重写文档管理。原 useLightragGraph 绑定普通非多重无向图及 queryGraphs，不能直接承载多谓词有向事实；M7 保留原组件并适配有向多重图，不重复造图谱页面。完整私有前端未编译。待 CI。

## M6e / 一致性与冲突自查

- M6c [CI 46805134162](https://github.com/Wavelet010/unstructToOnto/actions/runs/46805134162)：88 passed, 172 warnings in 10.95s；TrustGraph 生成源码检查通过。
- 导出只保留紧凑审核引用，最终 manifest 复核不读取整份抽取结果，避免重复载入候选及事实大对象。新增成功重抽恰逢导出时的 CAS 回归。ASCII 身份键增加完整标识边界，复合键缺失/冲突单测。功能关系冲突全部保留在 JSON 及 TTL 重ification中，但 TTL 不直接断言争议的多个目标，避免 OWL 推理合并不同目标。待最终 CI。

## M6f / 页面复用自查与补丁链验证

- [CI 46805309637](https://github.com/Wavelet010/unstructToOnto/actions/runs/46805309637) 含 M6 页面补丁的首轮 CI：88 passed, 172 warnings in 11.22s，四份补丁格式及源码检查成功。
- 新融合面板分页改为复用原 PaginationControls，删除自写上一页/下一页逻辑；追加真实 Git 测试，按顺序实际 apply 0002 新组件、0003、0004 涉及的新文件/修改 hunks。由于没有完整私有 LightRAG checkout，0002 既有文件的 hunk、真实前端编译仍未验收。待最终 CI。

- [CI 46805611137](https://github.com/Wavelet010/unstructToOnto/actions/runs/46805611137)：90 passed, 1 failed，新增真实 UI patch apply 测试发现 0004 的两个 hunk 上下文重叠。修正为单一连续 hunk；保留失败测试，重新验证。

## M6 / 本轮最终交付

- 最终验证代码 `e57386ae1de5cc050ab258fc9d0f7942834a2a03`；[CI 46805756265](https://github.com/Wavelet010/unstructToOnto/actions/runs/46805756265)：adapter-tests、trustgraph-source-check 均成功，**91 passed, 174 warnings in 12.88s**（M1–M5 原79项，新增11项融合/导出与1项真实 UI patch-chain 回归）。四份 patch 格式检查通过；真实 Git 对 0002 新增审核组件、0003、0004 新建/修改组件的实际顺序 apply 成功，修复上一轮重叠 hunk；仍非完整私有 LightRAG checkout/apply/build 或浏览器验收。原 TrustGraph 生成源码逐字节校验通过；真实 SQLite/RDFLib/FastAPI/FAISS，受控模型响应和模拟原存储契约，不是实际模型语义验收。
- 已交付：单 review 完整当前有效贡献快照、显式版本化身份字段/复合键、保守同名消歧候选、属性多值保留/关系功能冲突、不同谓词与方向、全量逐事实证据、JSON 与类型化 Turtle（原 TripleConverter、Term/Triple、PROV-O 常量/document_triples）、预览快照 CAS 下载、局部重抽替换旧事实；原审核弹窗新增真实融合及下载面板，复用原认证/Button/Checkbox/Table/PaginationControls。未复制源数据或建立额外事实库，无 LLM/Embedding 调用。功能关系争议在 TTL 中仅 reify 并标记 asserted=false，不直接断言多目标。身份键 ASCII token 边界检查，仍非语义身份证明。
- 自查：原 LightRAG 普通图谱按名称/节点对归并、来源限额/摘要以及前端非多重无向图均不符合完整事实契约，因此不直接复用普通图存储，也不重写分块/匹配/抽取；M7 应复用原图谱视图底层 Sigma/Graphology 和控制组件并适配有向多重图。导出仅保留紧凑审核引用，最终 SQLite 只核对 manifest；全量事实合并/序列化仍需内存，原存储与 SQLite 不具备共同事务，采用前后来源和完整 manifest 乐观验证。默认不自动合并同名，未持久化全局身份规则、未实现人工消歧确认与跨文档归并。TTL 原文字符偏移以解析后 chunk 为基准，不等于原文件位置；JSON 为完整业务无损导出首选。M6 当前完整指覆盖完成，不表示所有冲突解决或真实模型准确。
- M7 接续优先级：1) 获取固定私有 LightRAG 完整 checkout，实际 apply 四份补丁、原前端依赖安装/类型检查/build、服务启动及浏览器验收；如无权限明确记录阻塞，不声称通过。2) 用真实本体、长中文文档和配置好的 Ollama/OpenAI compatible LLM/Embedding 跑完整 M1–M6，核验每个阶段、真实分数、提示词、证据与 JSON/TTL，记录性能/错误、失败重试及复杂文本边界。3) 补齐原方案仍缺失的本体/预设 CRUD 图形页面、自由文本试抽取 UI、上传时指定模式、全自动免审可选模式、持久化后台任务/进度、分块编辑/拆合、可选 LLM 精排、人工消歧和多文档治理（后两项按用户优先级），优先原文档管理/上传/任务组件，不造重复基础设施。4) 复用原 graph viewer 组件适配只读有向多重图，从 M6 快照读取实体与关系/证据，不让普通 RAG graph 合并吞谓词、自环或方向；再离线部署打包和真实验收。每轮继续记录已做/未做及测试。固定两上游 gitlink 不变，不引入 GPTONTO。

## M7a / 本体管理与部署阻塞核查

- 核查当前环境 git ls-remote 无法解析 github.com，目标 unstructToOnto 是公开仓库、固定 lightrag-edp 为私有仓库。Connector 可读固定源码但无法完成本地 git checkout 或拉取 Bun/Python 依赖；不向公开仓库复制完整私有源代码，不修改仓库可见性/凭证。M7 完整构建/真实服务仍未验收。
- 0005 在原 DocumentManager 顶部添加真实本体管理 Dialog：TTL multipart 上传、版本替换、历史查看与原文下载、编辑 TTL、停用、历史恢复、显示类/属性/关系及兼容问题。沿用原 Axios 认证和 multipart 上传方式、原 Dialog/Table/Input/Textarea/Button；扩展已有请求 wrapper 支持 DELETE/FormData，不创建新认证。原接口版本 CAS 保护，未增加重复存储/CRUD 后端。补丁依赖 0002 已应用，待实际补丁链检查。

## M7b / 预设管理与共享范围编辑

- 0006 新增预设管理 Dialog（原文档工具栏）：真实 CRUD/版本/停用/复制、JSON 配置导入导出、名称/描述/匹配/抽取/排除规则、strict/expand、结构化本体类/属性/关系选择、逐条正负例文本和结果 JSON、已保存版本的实际 prompt 与自由文本试抽取（不写正式事实）。失效本体明确要求删旧范围重选，禁止静默迁移。保存使用选中版本时获取的 CAS 基线，刷新不静默覆盖；本体管理同样修正。
- 从 M4 原内联范围编辑提取 OntologyScopeEditor，复用原 Checkbox 等组件，按继承及 Domain/Range 过滤，不另造相同选择器；M6 身份字段选择复用同一属性过滤函数，最终权威仍为 M3 校验器。示例结果仍用 JSON 编辑，非结构化表单；真实前端构建/浏览器验收未执行。

## M7c / 预设导入与复用自查

- 修正共享属性选择器参数为只要求实际用到的 classes/datatype_properties，避免 M6 类型不匹配；旧本体范围未移除时禁用该本体新范围选择。关键词去空及去重。
- 新增 POST /ontology/profiles/validate，直接复用 M3 Pydantic、当前版本检查和 validate_profile，导入 JSON 前先校验，避免坏结构导致页面渲染失败；不保存记录，发布仍有 CAS。扩展原真实 Git UI 测试到 0005/0006；新增草稿校验测试，待 CI。

## M7d / 文档级持久化任务

- 检查原 document_routes.py 的 BackgroundTasks + pipeline_index_file：沿用 FastAPI BackgroundTasks 调度，不启动第二套模型队列或重写 pipeline。任务元数据仅存现有 SQLite review_jobs；真正匹配/确认/抽取仍由 M4/M5 service、CAS 和原模型队列处理，M6 完整快照检查复用。
- 三种明确 operation：match（仅无候选待匹配块）、extract（审核全完成后补齐当前缺失结果）、auto（明确选择才自动确认未修改的有效自动建议，人工草稿/低分无候选/空文本停在 awaiting_review，不默默跳过）。按原 M4 20/M5 8 块批次，成功已有结果不重复调用模型；失败可新建任务继续，历史/当前结果可追溯。任务状态、进度、取消及显式放弃残留任务持久化。同 review 只允许一个活动 job；取消在批次边界生效，不强行中断 provider。服务器重启不自动恢复/重放，显式放弃旧 job 及必要的 M5 running attempt 后再继续。待测试/UI。

## M7e / 任务控制页面与回归

- 0007 原审核弹窗新增真实任务入口、每2秒轮询活动任务、阶段与计数、失败原因、取消/放弃；自动确认需明确确认。活动任务期间限制本页审核/抽取/融合操作，服务端版本 CAS 仍是并发权威。关闭页面不取消任务，完成后刷新审核。
- CI 46812127750（M7c）：92 passed,176 warnings，实际 0002–0006 新 UI patch chain 通过。新增任务自动模式、人工草稿保护、空文本暂停、失败重试、重复任务/取消/放弃测试及 0007 patch apply 测试，待最终 CI。原 TestClient 执行 BackgroundTasks 不代表真实服务并发性能测试。

## M7f / 真实构建及验收入口

- scripts/install-api.sh 复用原 pyproject [api] extras + 本体依赖；scripts/build-webui.sh 应用固定补丁链、原 Bun lock frozen install、tsc --noEmit、Vite build 到原服务静态目录；无重复前端工具链。scripts/smoke-live.py 仅显式 --allow-write 执行独立测试数据，使用实际原 upload/track_status/分块、匹配与正式抽取 job、人工确认、JSON/TTL 导出及证据 offset 核验，报告12个已知设备-温度对覆盖；不自动删除数据、不输出凭证。
- docs/M7-integration.md 完整使用说明。当前环境无法检出私有源码/联网安装依赖、没有真实模型 endpoint，因此脚本未实际运行到真实服务；不能以模拟测试代替验收。下一批需实际 build/部署、上传时选抽取模式和原有向多重图适配等。待 CI。

## M7 第一批 / 本轮最终交付

- 最终验证代码 `ee353f0389c8dc708f3737ada7a4d33a634bfb43`；[CI 46812830779](https://github.com/Wavelet010/unstructToOnto/actions/runs/46812830779)：adapter-tests、trustgraph-source-check 均成功，**96 passed, 184 warnings in 13.99s**（M1–M6 原91项，新增草稿校验1项、文档任务4项）；七份补丁格式及 0002–0007 新增 UI 真实 Git 顺序 apply 通过；固定 TrustGraph 生成源码一致性通过。另经 GitHub connector 读取固定 LightRAG 的三个被修改原始文件，逐段重建 0001–0007 全部10个文件、33个 hunk，旧上下文和行数全部吻合。后者是源码上下文核对，不等于完整私有 checkout/git apply、tsc/Vite 构建或浏览器验收。
- 已提交 0005 本体管理、0006 预设管理与共用范围选择、0007 文档级任务 UI；实际原 API、版本 CAS、草稿校验、TTL 编辑/上传/下载/停用、预设复制/导入导出/正负示例/实际试抽取。共用 M4/M7 范围选择及 M6 属性过滤，沿用原 UI/认证请求。正负示例预期输出仍为 JSON 编辑器，非可视化实例关系编辑表单。
- JobRegistry/JobService 复用已有 SQLite 与 M4/M5/M6，使用原 FastAPI BackgroundTasks（原上传也采用），不复制模型队列、不重写分块/抽取/归并。任务状态与进度保存、每 review 一个活动任务、按批取消、显式放弃、失败继续复用当前成功块。match 默认不确认；auto 明确确认才采用未修改自动建议，人工草稿/空文本/无候选暂停。没有常驻重启自动恢复 worker；放弃后已发出的模型请求可能完成，旧 job 不再开始下一批；M5 残留 running attempt 另行处理。TestClient background task 契约测试并非真实异步吞吐测试。
- 新增 scripts/install-api.sh、scripts/build-webui.sh、scripts/smoke-live.py 与 docs/M7-integration.md。真实烟测使用唯一合成记录，显式 --allow-write；检查原生上传/track、匹配、人工与免审、原文偏移、JSON/TTL 与12个已知事实对覆盖率，不自动删除数据。脚本未实际对真实服务运行，完整 TypeScript 类型检查、Vite 构建、实际原服务和 LLM/Embedding 仍未执行：当前环境 github.com DNS 不通，目标仓库公开而固定 LightRAG 私有，默认 CI token 无权检出，无实际模型服务。未改权限或复制完整私有源码。
- M7 未完成，不勾选总体里程碑。下一轮优先：1) 在有访问权的真实环境执行 install-api/build-webui/serve/smoke，修复实际构建与模型运行问题；2) 接入原 UploadDocumentsDialog/原 upload multipart/track_status，上传时保存版本化本体授权/预设/模式及人工或免审策略，原处理完成后可靠建立 review/job（不能因页面关闭丢失；不可重写原上传/分块）；3) 原 GraphViewer/Sigma/Graphology 有向多重边只读投影（同对实例多个谓词、方向、自环与证据），保留原图谱控制/属性查看；4) 原长文档块编辑拆合及可选 LLM 精排；5) 对接固定 LightRAG 原 deploy/Dockerfile.base/build-offline.sh/compose，新增适配层及依赖，实际离线构建部署验收。跨文档归并、消歧人工确认、页面级原文件证据映射仍待后续。不引入 GPTONTO，不将模拟测试计作真实验收。

## M7 第二批 a / 持久化上传意图和原子任务衔接

- 原 upload pipeline_index_file 并发时可提前返回，不能把返回当作 processed。新增原 track_id 驱动的版本化上传意图登记、native doc_status/原 chunk 读取轮询、同事务创建 review+首个 job 及链接。默认人工待审核(match)，明确 auto；上传配置冻结本体版本、固定预设版本；失效/重复/失败不抽取。异常恢复显式 retry，claim token 防止旧 worker 再创建；已链接任务沿用原 job 控制。所有真实工作复用 M4/M5/M7，Runtime 共享原 registry/index/services，未增模型队列、未复制文档。
- 本提交后端核心；下一提交接原 multipart hook、UI、回归。当前未验证真实 native 服务。

## M7 第二批 b / 原上传入口与任务状态 UI

- 0008 仅改原 multipart upload 增加 ontology_plan（验证后强制 skip_graph，文件写入成功后登记原 track，登记失败清理本次文件；原入队 slot、校验、分块、文件上传和处理不改）。使用同一 BackgroundTasks 追加 handoff，release slot 后等待 native processed。原 Axios uploadDocument、UploadDocumentsDialog 批处理/进度/分块控制复用，新增选择本体/模式/固定预设/明确免审选项。默认人工审核；本体版本随请求提交，不依赖浏览器等待。
- 原 DocumentManager 工具栏增加本体上传任务状态（原分页、表格、Dialog；每3秒刷新），显示 track、首个 job 与审核 ID，失败或残留可显式重新衔接；不重复上传，不自动重建已关联审核。原文档审核页继续作为正式任务操作入口。待回归/完整原服务验证。

## M7 第二批 c / 上传回归及真实烟测更新

- 新增 tests/test_upload.py：原 track 暂不可见/处理中等待，匹配默认不调用 LLM，明确 auto 后复用 M7 完整提取，过期本体/原失败/重复/普通图谱模式拒绝衔接，非法 plan 写入前拒绝，token fencing、事务失败回滚、重复执行与超时显式恢复。原 M7 build/smoke 使用实际 ontology_plan multipart 与 handoff，不重复建立审核。扩展真实新增 UI 补丁链至0008。待实际 CI。

## M7 第二批 d / 只读图谱快照投影

- POST /ontology/reviews/{id}/graph 要求 M6 预览 expected_snapshot_id，复用 M6 全量有效快照校验与身份规则，不调用模型、不写原 RAG 图存储。投影沿用原 LightRAG graph nodes/edges payload；实体与有向谓词 edge ID 保持完整，保留属性/冲突/证据，不合并平行或反向边，自环标记。新增 API 及自环/反向边回归，待 UI 适配及 CI。

## M7 第二批 e / 原图谱视图接入

- 0009 复用原 GraphViewer/SigmaContainer/GraphControl/FA2/layout/zoom/fullscreen/search/legend/PropertiesView、原 useLightragGraph 的节点大小、位置、颜色和索引构建；只添加 ontologySource 和 epoch、M6 投影源分支、MultiDirectedGraph/稳定 edge ID/平行弧线，原普通图谱查询保持原模式。App 原 Tabs 改受控以便从融合快照切换原图谱页，关闭原审核 Dialog；forceMount 的旧普通查询结果用 epoch 栅栏防止覆盖本体源。原图谱属性面板改只读，保留类型/属性/证据、方向、谓词；不触发原图谱编辑/展开/剪枝。自环在 graphology 数据保留，节点 ↻ 标识且可从关系列表查看；Sigma 零长度边不强行画出。切换回普通图谱时重新加载原数据。完整 TypeScript/浏览器仍待真实构建，未声称实际渲染验收。

## M7 第二批 f / 图谱切换自查及回归入口

- 0010 源切换时先绑定空图、epoch 过滤旧 native 请求/重试/扩展、恢复普通空图 guard；快照构建失败不展示上一份事实，图谱状态栏区分完整快照和普通查询深度。保留争议边颜色及自环隐藏属性。扩展真实新增 UI patch chain 到0009，0010修改原始源码需固定 checkout/context 核验；真实烟测先等待 handoff 再读取分块，并保存/校验 graph-projection.json。待最终 CI。

## M7 第三批 a / 原图谱回归与离线镜像入口

- 上轮最终 CI [46820294149](https://github.com/Wavelet010/unstructToOnto/actions/runs/46820294149)，107 passed,206 warnings in 10.79s，两个 job 成功；另固定源码 0009/0010 的7个原文件、64个修改区间按序上下文核对通过。未完成真实 TypeScript/browser。
- 原 deploy/build-offline.sh 使用与当前实际源码目录不一致的 Dockerfile.base、复制 .env、source volume 可能遮蔽内建 webui，原 full compose 需要 Milvus 等外部容器。因此新增 scripts/build-offline.sh + stage-offline.py，复用固定 docker/Dockerfile 完整构建、原 Bun/uv.lock、entrypoint、原单服务 docker/docker-compose.yml（仅移除 build/源码配置挂载、改 env_file/pull_policy/默认本地绑定）、原 tiktoken cache downloader。构建只使用两仓固定 Git archive 与已提交补丁，不从工作目录复制 .env/data，不修改子模块。新增适配层 Dockerfile 保留 native 已装依赖版本，补齐本体依赖、pip check、离线 tokenizer cache；实际 image --network none UID1000 检查 import/FAISS/RDFLib/tokenizer/webui。生成单镜像 tar、架构/版本/镜像ID/依赖清单/checksum、原配置样例、部署脚本；目标 --no-build --pull never。默认单服务本地存储，外部存储和模型另行准备，不重复部署 TrustGraph/Milvus。实际构建机须具备私有 gitlink 权限、联网 Docker 同架构；本环境无 Docker/Bun、github.com DNS 失败，尚未构建/运行真实镜像。本提交待回归。

## M7 第三批 b / 打包回归与私有源码验证入口

- tests/test_offline_packaging.py：真实临时 Git 仓库 archive/apply/构建目录，忽略工作树未提交改动与非跟踪 .env/data，原 Compose 转换、wrong pin/坏补丁/重复目标拒绝、shell syntax、校验损坏/缺少配置拒绝；仅脚本契约测试，不是实际 Docker build。
- 新增可选手动 Private native build validation，仅 main，用户提供私有库只读 LIGHTRAG_READ_TOKEN secret 后可 stage/webui/image；不上传私有产物、不修改访问权限。公开仓库日志可见，建议本机执行真实构建。现未运行私有 CI。README 与 M7 文档新增离线使用入口；待回归。

- 公开仓库的手动私有验证工作流将源码 patch/tsc/build 详细日志转入 runner 临时文件，只输出成功/失败，不上传日志或产物；避免错误诊断中出现私有源码内容。仍建议本地完整构建。

## M7 第三批最终交付

- 最终验证代码 `db17b71322b53bb1c058dfd3497a569f8708e109`，[CI 46822543074](https://github.com/Wavelet010/unstructToOnto/actions/runs/46822543074)：**112 passed,206 warnings in 14.27s**，adapter-tests 与 trustgraph-source-check 均通过（原107项+离线打包5项）。上一提交 CI 46822466778 同样112项通过。实际新增页面 Git 顺序 apply（0002–0009 对新增 UI 文件）、10份补丁格式、TrustGraph 源码一致性成功。另使用固定 LightRAG 源文件，核对0001–0008的14个涉及文件/52个hunk、0009–0010的7个原始文件/64个hunk均上下文及行数吻合；0009对两份新增UI的修改已由CI真实Git apply验证。上述不是完整私有checkout、TypeScript/Vite build或浏览器验证。
- 本轮新增离线包构建/校验/部署入口，保留原完整Dockerfile、uv锁文件、Bun构建、entrypoint、单服务Compose与数据路径。新适配层不重建原分块/抽取模型基础设施。仅在成功完整构建、实际断网镜像检查及Compose验证后发布输出目录。构建从已提交Git归档生成隔离目录，未提交业务数据或配置不打包；目标禁止pull/build，外部数据库及LLM/Embedding仍须准备。默认本地存储与本地端口绑定，不默认部署Milvus。可选私有源码手动验证workflow仅main，不上传私有产物或详细日志；未配置token、未执行。
- 本环境再次核查：无docker/Bun、github.com DNS无法解析、无真实模型服务。因此本轮没有生成image.tar，未完成实际镜像构建、Docker启动、完整前端编译、浏览器或真实模型烟测；不得称离线部署通过。原M7总体仍未勾选。优先在授权联网同架构机器执行 scripts/build-offline.sh 或私有源码验证；处理真实tsc/uv/docker等错误，实际启动后执行 smoke-live.py，核对抽取质量与性能。后续功能优先考虑文档块编辑/拆分/合并（保留原始块及证据映射、冻结审核版本，不直接改原存储），再接可选LLM候选精排；人工消歧/跨文档及自动恢复仍待。固定两上游不变，不引入GPTONTO。

## 综合审计第一批 / 修正严格预设与决策生命周期

- 发现原 strict 人工范围可新增预设外但本体授权内的类/属性/关系；新增唯一的 profile_bounds 校验，保存/确认、历史冻结结果读取/正式抽取/导出共同复用，历史违规配置可解锁重置但不继续发布。原 expand 仍允许授权内人工扩展。新增真正 reset（清空候选、建议、决定；锁定须先解锁），与采用旧自动建议 auto 区分；decision_generation 防止重置或改变后选择相同范围时旧结果重新成为当前事实，保留历史；lock/unlock 不使事实失效。删除 M7 Runtime 接入后 review/extraction/job 路由未使用的重复构建分支。新增4项回归，待 CI。UI reset 待下一提交。

## 综合核验与继续构建（M7 第四批）

详见 [docs/PLAN-AUDIT-M7.md](docs/PLAN-AUDIT-M7.md)，包含原计划追踪、复用与冗余审计、缺口和优先级。新增 H 标题事件边界（0011，原 S+R+hard guard+sidecar，非语义事件识别），真实 native 检查纳入离线 image gate 但尚未执行。新增解析文档偏移（可验证才保存，JSON/TTL 证据；非原文件坐标）、自动流程排除生成 drawing 等非原文文本。严格预设/重置及旧事实 generation 修复、统一 Runtime、共享 ontology snapshot 和避免加载 TTL/无关预设。新增 0012 重置界面，第一次补丁 CI 失败后修正上下文。当前已知 CI 46825552665 为 126 passed（不含后续重置 UI 和 SQL 回归）；最终 CI 见下一记录。README 改为现状说明，历史保留于阶段文档。本轮无 Docker/Bun，github.com DNS 不可解析，私有完整构建、真实模型、浏览器和实际离线镜像尚未验证。下一优先级为实际构建/烟测和有原文映射的人工分块修订，再做 LLM 精排及跨块语义补全；不应扩大为独立基础设施。

最终代码回归（7a0e151）：[CI 46825954396](https://github.com/Wavelet010/unstructToOnto/actions/runs/46825954396)，adapter-tests、trustgraph-source-check 均成功，127 passed, 222 warnings in 17.41s。新增测试包含严格预设/重置、H 边界契约、证据映射、自动任务非原文保护和元数据查询；真实新增 UI 补丁链顺序 apply（含 0012）通过。H 的真实 LightRAG S/R 模型环境检查仅已加入离线镜像验收门，尚未实际执行。此后的提交仅更新审计/说明文档。M7 不标记完整验收。


## M7 第五批 / 人工分块修订

- 固定上游没有人工调整原生分块的现成 API，复用原 text_chunks 读取、原 tokenizer、原审核/匹配/抽取/导出/任务及原 UI 组件。不修改 native storage，不额外保存原文、不新建模型队列。新增 review_chunk_derivations 与 review_layout_edits，仅保存不可变原文切片配方、版本及替换历史。当前 review 的有效 chunk_ids 与 native_chunk_ids 分离；精确重叠校验、明确人工分隔符、Unicode 偏移、32块/字符/token 限制；锁定/活跃任务拒绝，预览哈希和乐观版本校验。
- 变更块新 UUID 并重新待匹配；同一编辑选区内完全不变的块原 ID/决定/抽取结果不动；退役块历史保留，当前 readiness/progress/融合/export/graph 仅使用有效布局。原有匹配及正式抽取不增加新逻辑，证据新增 native_source_spans 映射，人工接缝不可引用，可信连续文档位置保留。新增 0013 前端面板（原组件、同页选相邻块、光标切分点及历史）；实际浏览器未验收。
- 后端第一轮 134 项通过（CI 46827617786）；新增 UI 补丁链 CI 46827906912 success。随后补充活跃任务/attempt 防护、过期预览与布局、原生 token/多模态限制、过期导出快照回归及界面预览一致性，最终回归见下一记录。未实现任意原文改写、跨页界面选区、一键撤销；没有声称真实原服务或模型通过。详见 docs/M7-manual-chunks.md。

- 最终代码版本 9d068397ba8ad5b86faa7f4571e099b1965394be：[CI 46828397383](https://github.com/Wavelet010/unstructToOnto/actions/runs/46828397383)，adapter-tests、trustgraph-source-check 均 success；138 passed, 244 warnings in 13.48s。人工分块新增 11 项回归（127→138）；上一轮 352c98e CI 同样 138 passed。包含真实新增 UI 补丁顺序 apply、原上游源码一致性检查，不等同于实际私有 LightRAG TypeScript/Vite 编译、浏览器或真实模型验收。下一步优先实际部署验收、上下文匹配及可选 LLM 精排；跨页选择、撤销式新修订和跨块事实补全仍待。


## M8 文档优先工作台（改造分支）

实现上传默认先解析、初始分块；现有工作台新增原策略重分块、全文拖选增删/修改、三种抽取策略和默认提示词、逐块提交/轮询状态。复用原 native chunker、审核/预设、抽取尝试和模型队列。保留旧 API、历史以及证据校验。不改原始文档存储。见 [M8 说明](docs/M8-document-workflow.md)。当前基线 LightRAG gitlink 与原脚本 pin 不一致且新提交在远端无法读取，未实际验证完整原生构建、浏览器、真实模型及复杂文档六策略；适配 CI 检查见分支/PR。旧 CI 因 vendored TrustGraph 改动错误收集上游测试，已限制到自身 tests，并独立核对原 TG 源码。保持 main 不动，待验收再合并。

## M8 / 文档图谱源管理与批量抽取

- 基于 main `36ae891`（PR #2 已合并），补丁 0026 扩展原生 `DocumentManager.tsx`、`SiteHeader.tsx`、`App.tsx`、`GraphViewer.tsx` 与已有 `OntologyReviewDialog.tsx`：文档列表优先文件名，ID 留在悬浮详情；移除独立本体与预设顶栏，保留文档工具栏的管理入口；抽取页复用选类范围编辑器与冻结预设查看/切换，明确只覆盖当前块。当前决定变化使旧事实失效，须重新抽取；不影响其他块。
- 复用 `review_jobs` 与 `ExtractionService.prepare_queue/execute_prepared`，新增 `retry_failed`（当前失败、失效、已放弃及部分成功，部分成功按原 supplement 合并），`extract_missing`（当前无抽取尝试，不重复成功/失败/跳过）。跨全部分块而非前端当前页；每批最多8块，继续使用原模型队列与 CAS。未设置范围的非整文模式块提示待设置，不擅自向量匹配或覆盖人工决定。支持后台任务进度和取消。
- 新增 `/ontology/graph-sources`、`DELETE /ontology/graph-sources/{document_id}`、`POST /ontology/graph-sources/global/graph` 和 `.../global/export`。复用现有 M6 `FusionService`、`project_graph`、LightRAG 2.0 序列化与原 Sigma 图谱，不新建知识图谱存储。默认每文档取最新仍有效并包含抽取结果的审核，支持部分结果；全局不按名字跨文档合并，保持各文档证据、来源和关系，证据 ID 按文档命名空间隔离并保留原 ID。全局导出不选择类别，单一 LightRAG 2.0 JSON，不包含本体定义；导出不截断。旧 receiver 模型存在 10,000 实体/20,000 关系/50,000 证据的单次导入限制，超限应在接收端分批导入或提高限制，本轮未改接收端。全局大图浏览器内存/布局性能待实测。
- 图谱源手动删除仅清除相应文档全部抽取尝试（含历史），保留原文、分块、配置；要求无活动任务。原生 `LightRAG.adelete_by_doc_id` 的成功和已不存在路径及 document_routes `clear_documents` 调用清理，物理级联 SQLite 中抽取尝试、审核块/布局/派生、审核会话、任务与已关联上传意图；保留共享本体/预设和身份规则。图谱源列表补偿检查原生状态，未找到才清理，存储异常不视为删除；活动的旧任务不再发布已删除结果。
- 验证：使用仓库自带的 LightRAG `47f67ae9` 源码归档顺序应用 0001–0026，并使用归档的 package-lock 安装依赖（npm ci --legacy-peer-deps --ignore-scripts），TypeScript `tsc --noEmit` 和 Vite build 成功。当前 main gitlink `cfb52d20` 不存在于远端可检出的 refs，无法在固定提交上执行完整构建。本轮未改 gitlink、未打 Docker 离线镜像、未使用真实 LLM 或对用户数据执行删除。新增回归覆盖批量状态、跨页、部分结果导出、来源删除、删除活动抽取后的写入防护、全局证据 ID 和接收端 2.0 模型。后续：在本地真实服务确认删除、展示和大规模导出性能。

## M8 / LightRAG 2.0 属性键与下载命名

- 与 ontology-platform 的 TTL 导入及实例属性匹配规则核对：接收端按已发布本体的 `propertyKey` 精确匹配。LightRAG 2.0 导出优先使用 TTL 的显式 `onto:propertyKey`；旧本体未声明时，取属性 URI 局部名（兼容 URN），仅移除当前类或声明域类的 `类名_` 前缀，保留原始大小写和其他下划线。明确声明的业务键原样使用。
- 原始 IRI 仍在 `rawAttributes.propertyUri`，本体、原生抽取记录、RDF、证据及不同来源的属性断言不变。导出共用转换器，覆盖选择导出、单文档全量和全局全量。升级自动从历史 TTL 刷新派生 schema，版本哈希不变，无需重新抽取；已下载的旧 JSON 需重新导出。
- 单文档 JSON 文件名为源文档名称（替换原扩展名），TTL 同样保留文档名称并使用 .ttl；全局文件名为 lightragYYYYMMDD.json（WebUI 传浏览器本地导出日期，直接 API 使用服务端日期）。UTF-8 Content-Disposition 同时支持直接 API 下载与两处 WebUI 下载，跨域暴露该响应头。
- 新增回归覆盖 URN、类名前缀与组合前缀、显式属性键、普通下划线、同名断言不覆盖、旧 schema 的抽取结果升级后无需重新抽取、单文档与全局 2.0 接收契约、中文文件名和日期。前端在 LightRAG 47f67ae9 源码归档上应用至补丁 0027，TypeScript 类型检查及 Vite 编译通过；未在远端无法获取的固定 gitlink cfb52d20 或实际 ontology-platform 部署中执行端到端测试。

## M8 / 知识图谱节点抽取属性详情

- 补丁 0028 扩展原生 LightRAG `components/graph/PropertiesView.tsx`，复用原 `GraphControl.clickNode`、Zustand `selectedNode`、`RawGraph.getNode` 及关系详情，不新增图谱存储、接口或交互框架。新建的 `OntologyNodeAttributes.tsx` 仅补足原组件缺失的结构化抽取属性渲染：名称/业务键、全部实际值（包括 0、false、多值）、单位、可展开的原文证据及文本块；空节点明确显示无属性。点击后面板固定，移开鼠标不丢失详情；可关闭，长内容可滚动。原始技术元数据折叠保留，普通原生图谱的属性编辑和关系跳转仍沿用原代码。
- `FusionService.build(...,"graph")` 在现有冻结本体范围和快照一致性验证中调用 `project_graph`；复用上一轮导出业务键映射并从冻结 schema 补充显示名（有中文标签优先），不改原始属性 URI、值、证据、原生 JSON 或 LightRAG 2.0 导出。指定快照、最新单文档及全局图谱均走同一投影；保留原有 review 级 ID 隔离及文档独立值。
- 验证：后端全量 215 个测试通过，追加真实归档 PropertiesView 补丁链测试 1 个单独通过（合计 216）；WebUI Bun 属性渲染测试 2 个通过，TypeScript 检查和 Vite 构建成功（47f67ae9 归档应用到 0028）。使用临时测试夹具加载真实 GraphViewer/Sigma 组件，在无头 Chromium 中实际点击节点，验证多值、单位、展开证据、移开鼠标后保持详情、关闭详情；未改入生产测试假页面。固定 gitlink cfb52d20 仍不可检出，未在真实用户文档、LLM 或离线容器上验收。

## onto 嵌入工作台

- 补丁 0031 使用原生上传与文档状态登记文件，流水线在工作台点击「开始分块」后才处理。复用原工作台的分块、审核与抽取；两页共用原 Tabs，图谱默认查询全局快照。嵌入时经父子窗口消息切换主题，中文固定。
- 应用与验证入口：补丁链追加 0031，重新构建 LightRAG WebUI 后加载。真实模型和两服务浏览器联调待验收。

- 补丁 0032 将首轮分块移到审核任务第一步。上传只登记文件，列表显示已完成和待建审核；创建空审核后，应用分块策略才解析并按选择生成审核文本块。已通过 TypeScript、Vite 构建及临时容器实测，验证创建前后均为 0 个块，应用固定 Token 策略后生成 1 个块。
