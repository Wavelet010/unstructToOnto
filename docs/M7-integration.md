# M7 第一批：管理界面、文档级任务与实际验收入口

M7 尚未全部完成。固定私有 LightRAG 完整源码在当前执行环境无法 Git checkout（DNS 解析失败；公开目标仓库默认 token 无法读取私有 gitlink）；不复制完整私有源码到公开仓库、不修改权限。下面的脚本是实际验收入口，不代表已经跑过真实构建/模型。

## 在有仓库权限的联网构建机

```bash
git clone --recurse-submodules https://github.com/Wavelet010/unstructToOnto.git
cd unstructToOnto
git submodule update --init --recursive
python3 -m venv .venv
source .venv/bin/activate
bash scripts/install-api.sh
bash scripts/build-webui.sh
```

build-webui.sh 使用原 Bun lock、原 TypeScript 和 Vite，先应用固定补丁链，执行 tsc --noEmit 后构建至原 lightrag/api/webui。已有 node_modules 时可 --skip-install；不覆盖未知源码修改。install-api.sh 复用原 pyproject API extras，再安装本体适配依赖。实际原依赖版本、设备架构、OS 与离线包仍需要在用户构建机测试。不要把开发机的 .venv 直接复制到不兼容架构机器。原 LightRAG deploy/build-offline.sh 及镜像/存储编排保留，M7 后续再对接适配代码和本体依赖至实际离线镜像。

运行使用原 LightRAG .env 与 CLI（固定源 deploy/env.example，配置自己的模型及存储）。建议独立测试 workspace、working/input 目录，不在生产数据上首次验收。保留原认证，真实 LLM 与 embedding endpoint 使用原配置；不额外部署 TrustGraph 模型服务。

```bash
bash scripts/serve.sh --host 127.0.0.1 --port 9621
```

## GUI 真实功能（已提交补丁，完整 TypeScript/浏览器仍待实际构建）
原文档管理顶部：本体管理（TTL 上传、版本、原文编辑/下载、停用、兼容问题）；抽取预设管理（类/属性/关系、业务提示、匹配规则、正负示例、JSON 导入导出、版本/复制/停用、已保存版本试抽取和实际 prompt）。M4 审核与预设管理共享 OntologyScopeEditor，M6 使用同一属性过滤函数；服务器仍执行原 M3 约束校验。导入先调用 /ontology/profiles/validate，草稿校验不发布。

原上传界面：仍须勾选 skip_graph（跳过普通知识图谱）。原文档列表 processed 后进入本体匹配审核，选择授权本体、预设和模式。M7 本批尚未实现上传时直接指定本体模式与自动创建任务；后续复用原 upload 及 track_status。

## 文档任务 API
前缀 /ontology/reviews/{review_id}/jobs。
POST {operation:"match"|"extract"|"auto"} 返回 202、job_id。GET 列表、GET /{job_id} 详情、POST /{job_id}/cancel、POST /{job_id}/abandon。原 FastAPI BackgroundTasks，实际模型仍是 M4/M5 native queues。每个 review 同时最多一个活动 job。默认 match 只匹配未有候选的待匹配块，返回 awaiting_review（人工选择/确认），extract 仅在审核就绪后补齐缺失成功；auto 明确选择才确认未修改的自动建议并抽取。低分无候选、空块、人工草稿留待审核，不擅自跳过。已成功块复用；强制重抽使用原单块接口。取消在操作/批次边界生效，不撤销已写结果；放弃是异常残留恢复，不强杀 provider。重启无自动重放，明确放弃遗留 job（和必要的 M5 running attempt）后新建任务。页面每2秒轮询活动任务。关闭页面不取消服务端工作。原模型队列和版本CAS不改变。

## 真实模型烟测（会写入独立测试记录）
在已启动的测试 workspace 上执行：
```bash
# 需要认证时预先以环境变量提供 LIGHTRAG_API_KEY / LIGHTRAG_API_TOKEN
python scripts/smoke-live.py --url http://127.0.0.1:9621 --allow-write
```
脚本使用真实 /documents/upload、/documents/track_status、原分块 API、新本体/预设 API、全量匹配 job、人工确认一个块、auto job、M6 快照及实际 JSON/Turtle 下载。随机 ID 隔离测试对象；不自动删除数据。输出 input.txt、expected.json、真实 matching.json、prompt.json、任务记录、fusion-preview.json、ontology-instances.json/ttl、report.json。对每事实证据用原文本块核对字符偏移，RDFLib 反解析 TTL，并记录12个已知设备-温度对覆盖率；基础链路通过不等于质量通过。需要全部 gold pair 命中时加 --require-full-gold。模型语义准确率和速度需用真实语料继续评测。此脚本并未在本轮当前环境运行，不能称为真实模型通过。

## M7 后续缺口
真实源码 checkout/完整前端编译、浏览器验收、真实服务及模型运行、原上传界面选择本体抽取策略及任务衔接、原有向多重图展示、块编辑拆合、LLM 精排、人工消歧/跨文档、实际离线镜像验收。当前模块通过的测试数和提交见 DELIVERY.md。

## 本轮验证

[CI 46812830779](https://github.com/Wavelet010/unstructToOnto/actions/runs/46812830779)（代码 `ee353f0389c8dc708f3737ada7a4d33a634bfb43`）：96 passed, 184 warnings in 13.99s；两个任务均通过，七份补丁格式与新增 UI 真实 Git 应用成功，固定 TrustGraph 源码一致性通过。逐段核对固定 LightRAG 源码及补丁链全部33处 hunk 上下文吻合。未执行完整私有 checkout/tsc/Vite/浏览器/真实模型 smoke。本轮 M7 第一批完成，不代表 M7 总体验收完成。

## M7 第二批：上传即登记抽取模式

0008 扩展原 `/documents/upload` multipart 新增 `ontology_plan` JSON；非本体上传不变。选择本体模式后强制 `skip_graph=true`，原文件校验/解析/分块/队列仍由 LightRAG 完成。请求示例：

```json
{"scope":[{"ontology_id":"devices","version":"<实际64位版本>"}],"review":{"ontology_ids":["devices"],"mode":"hybrid","fixed_profile":null},"operation":"match"}
```

`operation=match` 默认匹配待人工审核，`auto` 明确允许自动确认未修改自动建议。每文件按 native track_id 持久化一份配置，原分块 processed 且所有块实际可读后，同 SQLite 事务登记审核及首个 job。关闭页面不影响执行。`GET /ontology/uploads?offset=0&limit=20` 返回 items/total，`GET /ontology/uploads/{track_id}` 查看；`POST /ontology/uploads/{track_id}/retry` 仅未关联的失败/残留任务显式重试，旧 token 被作废，不会重复创建 review。已关联任务通过原审核页控制。等待最多3600秒；超时或重启后显式重试；不自动重启模型任务。上传时本体版本或固定预设版本变化会拒绝，不自动重新绑定。内容重复/原处理失败不产生审核。新烟测使用实际 ontology_plan 上传和自动 handoff，不另建审核任务。仍未实际运行真实原服务。

## 本体图谱

完整归并预览后点击查看本体图谱。POST /ontology/reviews/{id}/graph 需要 expected_snapshot_id，返回原 LightRAG graph payload + snapshot_id；同一对实例的不同谓词、方向、自环、证据全部保留。不写原普通图谱。复用原 GraphViewer、FA2、布局/缩放/搜索/图例/PropertiesView；有向多重图使用稳定边 ID 与平行曲线。图谱是当前预览时刻的只读快照，更新须返回审核重新预览；从图谱返回普通模式会重新加载原数据。自环在 graphology 与属性面板保留，节点 ↻ 标记，零长度边不直接绘制。大图沿用原边点击事件性能门槛，可从节点关系详情查看边。源切换清空旧图并以 epoch 拒绝旧异步结果，禁止本体图编辑、原查询扩展与剪枝。新增 graph-projection.json 烟测产物。完整私有前端编译/实际图形交互未验收。

## 离线完整镜像构建（第三批）

见 [deploy/README-offline.md](../deploy/README-offline.md)。联网 Linux 构建机须与目标 Docker 架构一致，使用 scripts/build-offline.sh NEW_OUTPUT_DIRECTORY。脚本按当前已提交 HEAD 和固定 LightRAG gitlink 构建隔离目录，原工作树不修改，完整 Git apply、原 TypeScript/Vite、uv lock、原 entrypoint、依赖兼容校验和真实断网容器检查均为门槛；失败不发布输出目录。默认原单服务/本地存储，模型和外部数据库不包含在镜像包中。生成 image.tar 及 SHA256SUMS，离线端校验后 --pull never --no-build。已有数据和 .env 不自动覆盖。首次部署默认宿主机127.0.0.1绑定，远程访问需显式配置认证。现环境尚未执行真实 build。

可选 GitHub Actions 手动 Private native build validation（仅 main，stage/webui/image），需所有者设置只读 LIGHTRAG_READ_TOKEN secret 能读取固定私有 lightrag-edp；默认公开仓库 CI token 不够。不要在公开仓库发布私有源码、镜像或构建产物。该工作流尚未运行。工作流将补丁/编译/镜像构建详情重定向至 runner 临时日志，只输出通过或失败，不上传日志；若失败在有权限的本机复现并排查。
