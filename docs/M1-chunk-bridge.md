# M1：复用 LightRAG 分块与读取接口

## 不重造分块/任务

指定版已有 F/R/V/P/S 及上传表单 skip_graph（内部 process_options '!'），在原 pipeline 中先写 text_chunks 和 chunks_vdb，跳过开放 KG 抽取，最终状态 processed。保留原解析、任务、进度与上传 UI，不另写分块算法、上传 API 或存储。

新增接口仅提供已有分块的读取，供匹配和证据模块使用：

GET /ontology/documents/{doc_id}/chunks?offset=0&limit=100

使用原服务的 combined_auth；文档缺失 404，未处理完、未使用 skip_graph、分块缺失/归属错误/并发状态变化 409。返回原始 chunk 字段（heading/sidecar 等如有则保留），source_revision、total、offset、limit。页码与字符偏移不存在时不补造。

## 手动验证（待真实上游运行验证）

1. clone --recurse-submodules，安装固定版 LightRAG 原有依赖，准备原有配置及前端资产；按原项目文档操作。
2. 在放置 .env 的运行目录使用绝对路径运行 bash /path/to/unstructToOnto/scripts/serve.sh；脚本仅应用可审查路由补丁并复用原 server。当前不包含新的 Docker 镜像构建。
3. 原版上传页选择 F/R/V/P/S，并勾选跳过图谱（skip_graph=true）；S 的 parser profile 是原版解析配置，不是后续抽取预设。待处理完成，原有 track_status 或分页接口取得 doc_id。
4. 通过原服务 Swagger 或 HTTP 调用新增接口；确认正文、标题、sidecar 与实际上传文件一致，分页正确；未勾选 skip_graph 的文件应拒绝进入本体抽取。
5. 原上传进度及默认 KG 模式应保持不变。

## 本轮验证

本地 python -m pytest -q：10 passed（模拟原 storage 接口，真实 FastAPI TestClient；不是 LightRAG 或模型端到端测试）。由于本地 DNS 不可访问 GitHub，未 checkout 完整上游，不能声称已验证原服务启动或所有存储后端。尤其需要测试不同存储返回契约、完整文档状态/分块持久化以及原始 chunk ID 是否可区分重复文本。分页 source_revision 用于后续检测失效，不能替代事务快照。

## 复用反思

不需要自建分块调度、重新分块或单独 text 存储；也不需要先跑一次普通 KG。接口是下一阶段 TrustGraph 消费原始文本块所需的最小新增边界。读取层无模型或向量运算；后续不要用 embedding_text 替代可追溯的正文。尚未实现匹配页面，未创建占位 UI。
