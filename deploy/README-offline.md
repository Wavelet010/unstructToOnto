# unstructToOnto 离线镜像部署

本目录是联网同架构构建机通过 scripts/build-offline.sh 生成的发布包。只有构建成功、真实镜像无网络检查及 Compose 配置校验通过才会生成。镜像包含固定 LightRAG 原服务、全部补丁后的原 WebUI、TrustGraph 复用模块及本体适配依赖。模型和外部数据库不是本包的一部分。

1. 将整个目录复制到离线 Linux 服务器，安装与架构匹配的 Docker Engine / Compose v2。
2. `cp .env.example .env; chmod 600 .env`，编辑原 LightRAG 模型/Embedding/存储配置。原默认本地存储可直接使用；配置真实内网或本机模型，勿保留示例密钥。容器访问宿主机模型使用 host.docker.internal 或可达地址，不使用容器自己的 127.0.0.1。EMBEDDING_DIM 必须匹配模型。根据需要关闭未部署的 VLM、外部解析和 rerank。
3. 默认 BIND_HOST=127.0.0.1；远程访问才显式改为 0.0.0.0，并设置 LIGHTRAG_API_KEY 或原 AUTH_ACCOUNTS/TOKEN_SECRET。原 Compose 的 env_file 将配置注入服务，不需要把 0600 .env 改成全员可读。PORT 是宿主机端口，容器内仍为9621。
4. `bash deploy-offline.sh` 校验 SHA256、架构、镜像 ID，docker load 后使用 --no-build --pull never 启动。WebUI: http://127.0.0.1:9621/webui（以配置的地址端口为准）。
5. `docker compose -f compose.yaml logs -f lightrag` 查看日志；`docker compose -f compose.yaml down` 停止，保留 data。SQLite 本体、预设、审核和证据均在原 rag_storage/workspace 下，随原存储统一备份。不要删除 data。此包默认仅原单服务 Compose，不捆绑 Milvus 等外部服务；如采用外部存储，另按原部署方式准备服务。

真实模型验收（显式写测试数据）：在独立测试部署中运行

```bash
docker compose -f compose.yaml exec lightrag python /app/ontology-smoke/scripts/smoke-live.py --url http://127.0.0.1:9621 --allow-write --output /app/data/rag_storage/smoke-unique
```

如使用账号认证，需通过 exec 的环境变量提供 LIGHTRAG_API_TOKEN；API key 环境变量由 Compose 注入。输出目录须不存在。检查 report.json、实际匹配/提示词/图谱/证据/JSON/TTL，不把网络隔离镜像检查当作真实模型验收。

升级：新版本重新联网构建整包；保留并备份原 data/.env，停旧服务后将新包的镜像及清单/compose 替换至原部署目录，再启动；避免并行写同一个 SQLite 或原存储。无需复制源码或重装依赖。不要直接使用原 rsync 更新脚本覆盖镜像内的前端。


## 本地 Ollama 抽取超时

当抽取角色使用本机 Qwen3（如 qwen3:8b），可在 .env 中设置
`EXTRACT_LLM_TIMEOUT=1800`（秒）、`EXTRACT_MAX_ASYNC_LLM=1` 和
`EXTRACT_DISABLE_THINKING=true`。只调整抽取角色，不覆盖其他角色的超时和并发。
修改后使用 Compose 重新创建服务容器，保留 data；单纯 restart 不会重新加载 env_file。
如果仍出现 ReadTimeout，先在 Ollama 宿主机查看 `ollama ps`（模型运行位置和实际上下文）
以及模型日志，确认是否 CPU 推理、内存/显存不足、排队或模型服务异常。
不要反复强制提交同一块，也不要无限提高超时。若确需恢复 Qwen3 的思考模式，
将 EXTRACT_DISABLE_THINKING 设置为 false 后重新创建容器。
