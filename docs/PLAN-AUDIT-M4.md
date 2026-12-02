# 原方案核对（M0–M3 → M4）

基线：目标仓库 f7407813eea38adf38f52d6b1d3e38e862326512，固定 LightRAG 47f67ae9dd9c20542e4fb772cf8779b953c25c3a 与 TrustGraph 62dc5b9a62d55253205c8dffc9fdf2e3ca75d9b3。不使用 GPTONTO。

| 最初方案 | 真实状态 | 处理 |
|---|---|---|
| 原文上传、F/R/V/P 分块 | 原 LightRAG 已有，M1 读取桥接，未运行私有服务 | 保持原 parser/pipeline；M7 实际联调 |
| H 混合分块 | 未实现，指定版已有 S 结构分块 | 先测 S/P，不能称 H 已交付 |
| TTL、本体管理 | M2 后端可用；复杂 OWL/跨文件引用受限 | 保持原文件及显式兼容性，不静默截断 |
| 本体相似度及候选 | M2 API 已实现真实 FAISS | M4 持久化候选 |
| 预设、业务规则、正负例 | M3 后端可用，保存即发布 | 不将预览当作 LLM 试抽取 |
| 双路匹配 | M2/M3 分别匹配，未统一 | M4 共用一个 query、scope、原索引 |
| 手工选择、锁定、批量 | 缺失 | M4 后端 |
| 文档上传时模式、预审开关 | 缺失 | M4 任务配置先从已有文档建立；M7 接入上传 |
| 原 UI 扩展 | 尚无实际前端改动 | 不标记页面完成；M4/M7 按真实组件接入 |
| TrustGraph 正式抽取、Few-shot | 缺失 | M5，不能只写另一套抽取器 |
| 事实级证据、归并、导出 | 仅 M3 示例证据校验 | M5/M6 |
| 离线 Docker 部署及进度 | 仅原服务启动补丁、原任务进度 | M7 真正验收 |

## 审查发现与修正

1. 两个匹配接口各自建 query，M3 还可能索引同一授权范围的子组合。增加可传递 query 与已构建 index/store 的内部入口，原 API 行为不变，M4 同一块只向量化一次。
2. M2 的原始依赖扩展仅一次，可能带入不适用属性/缺失父类链。候选保持原样；最终 allowlist 复用 M3 的类级属性/domain/range 校验，完整祖先只作上下文，不自动抽取。M4 不把原候选直接当作抽取许可。
3. M3 校验与审核需要同一规则：抽出 validate_selection/validate_examples 供 M4/M5 复用，按 URI+版本做授权；不复制继承算法。
4. 目前本体/预设向量索引缓存仍按范围组合，不保证不同范围完全消除重复索引。不要把 43 个适配测试当成真实模型验收。
5. 原 LightRAG `DocumentManager.tsx` 已有 Table/Dialog/Button 及上传/进度组件，原 `api/lightrag.ts` 已有请求层。后续真实页面应扩展这些，不能另写完整上传/文档管理。私有子模块默认 CI token 无法检出，真实前端编译仍是验收阻塞。
6. 原文来源：原 pipeline 保存 `chunks_list`、`text_chunks` 和 skip_kg metadata；继续读取 M1，不另造分块，不在匹配时用改写后的 embedding_text 冒充证据。源文档跨存储事务不可原子冻结，M4 用 revision + chunk fingerprint，M5 必须再校验。

7. 已追查原 `utils_pipeline.py::build_chunks_dict_from_chunking_result`：原版本优先显式 chunk_id（文档前缀）、其次顺序 ID，发生碰撞才 hash。M1 不需重新发明 chunk ID；仅验证持久化记录的归属和内容来源。极端碰撞、原存储后端分页行为仍须真实回归。
