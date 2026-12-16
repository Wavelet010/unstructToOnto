# unstructToOnto 离线运行包

适用环境：Ubuntu 22.04.1、x86_64/amd64、Docker Engine 24.0.7。
目标机只需要 Docker，不需要 Git、Docker Compose、Python、Node.js、JDK、pip、npm 或其他编译工具，也不需要连接互联网。

包内包含：

- `image.tar.gz`：完整的 Linux/amd64 运行镜像。
- `config.env`：大模型和 Embedding 的 OpenAI 兼容接口配置。
- `start.sh`、`stop.sh`、`status.sh`、`logs.sh`：运行管理脚本。
- `verify-offline.sh`：在禁止容器联网的情况下检查依赖、tiktoken 和服务启动。
- `SHA256SUMS`、`image-info.txt`：文件完整性和镜像信息。

## 1. 传输后先校验

在离线机进入本目录：

```bash
sha256sum -c SHA256SUMS
sh ./verify-offline.sh
```

验证脚本会：

1. 从本地 `image.tar.gz` 加载镜像，不访问镜像仓库。
2. 确认镜像平台为 `linux/amd64`。
3. 使用 `--network none` 检查 Python 依赖和四套 tiktoken 编码表。
4. 使用 `--network none` 启动真实服务并检查 `/health`。

验证期间容器没有网络，因此不可能下载任何运行依赖。

## 2. 配置模型

编辑 `config.env`，至少填写：

- `LLM_BINDING_HOST`、`LLM_MODEL`
- `EMBEDDING_BINDING_HOST`、`EMBEDDING_MODEL`、`EMBEDDING_DIM`
- 两个接口需要鉴权时，填写对应的 `*_API_KEY`。

接口必须兼容 OpenAI API。URL 通常以 `/v1` 结尾。
如果接口运行在离线机宿主机上，请使用：

```text
http://host.docker.internal:<端口>/v1
```

如果接口在局域网其他服务器上，填写该服务器的局域网 IP。模型推理接口是运行所需外部服务，但镜像不会从互联网下载模型或软件。
Reranker 默认关闭，不是启动和本体抽取的必需项。

## 3. 启动

```bash
sh ./start.sh
```

脚本固定使用 `docker load` 和 `docker run --pull never`，不会执行构建或拉取。
默认发布到所有网卡的 `9623` 端口：

```text
http://<离线机IP>:9623
http://<离线机IP>:9623/docs
http://<离线机IP>:9623/health
```

如果离线机 IP 仍为 `172.129.200.91`，则其他机器访问：

```text
http://172.129.200.91:9623
```

请确保目标机防火墙允许 TCP 9623。若只允许本机访问，可改为：

```bash
BIND_HOST=127.0.0.1 sh ./start.sh
```

## 4. 管理和数据目录

```bash
sh ./status.sh
sh ./logs.sh
sh ./stop.sh
```

`stop.sh` 只删除容器，不删除数据。持久化数据位于：

- `data/rag_storage`
- `data/inputs`
- `data/prompts`

## 5. 安全提示

服务默认监听 `0.0.0.0`，局域网其他机器可以访问。若网络并非完全可信，请在 `config.env` 中配置 `LIGHTRAG_API_KEY`，或同时配置 `AUTH_ACCOUNTS` 与 `TOKEN_SECRET`。

镜像标识：`unstruct-to-onto:b16ac4e-amd64`。

## 6. 与 ontology-platform 分机部署（可选）

在抽取服务器使用本仓库集成分支构建的镜像。每个独立项目配置专用抽取实例和持久化卷，不与其他项目共用。编辑实际的 `config.env`：

```env
LIGHTRAG_API_PREFIX=/api/v1/knowledge-import/remote
UNSTRUCT_TO_ONTO_PROJECT_KEY=replace-with-published-project-key
LIGHTRAG_API_KEY=replace-with-a-strong-service-secret
CORS_ORIGINS=
```

此模式下不配置 `AUTH_ACCOUNTS`；用户由前置平台认证。抽取服务器 TCP 9623 仅允许本体平台服务器访问；用户浏览器不需连该端口。使用 HTTPS 或可信隔离内网，避免服务凭证经不可信链路明文传输。

本体平台读取 `GET /ontology/integration` 核对项目、前缀和 LightRAG 2.0 导出契约；然后代理原版 WebUI 的资源和 API 请求。`POST /ontology/integration/reviews/{review_id}/export` 复用保存的身份规则和原版导出器，默认不允许部分抽取；不会向接收端数据库写入。全量导出仍使用 PR #3 原接口。

这是集成源码配置说明，当前未重新构建离线 Docker 包，也未进行两台实际服务器联调。
