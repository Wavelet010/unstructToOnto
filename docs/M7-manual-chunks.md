# M7 第五批：人工分块

## 功能与不变量

在原 LightRAG 文档完成 skip_graph 处理后，进入原文档管理的本体匹配审核。选中当前块可拆分；勾选同一页内按文档顺序相邻的 2–20 块可合并或调整边界。预览由后端生成；在只读原文中放置光标并添加切分点，保存前显示新块与原始来源切片。零切分点表示合并多个块。最多生成 32 块；预览 256000 Unicode 字符，每块 32000 字符、原生 embedding token 上限及最多 256 原始切片。锁定块先解锁；存在活跃文档任务或 running 抽取时拒绝保存。前端同页选择限制不是后端 API 限制。

**不修改原始 text_chunks、doc_status、向量库、原解析文档或原分块器**。新块仅属于当前 review，其他独立审核不受影响。保存时以 layout_revision、选中块 revision、预览哈希、原始块指纹检查并原子替换。保持完全相同切片的当前块 ID、原审核与结果；受影响块使用新 manual UUID，待匹配；退役 ID 不会重新生效。旧决策/抽取历史继续保留。无自由文本改写（人工修正文档应另行设计纠正来源，不能作原文证据）；没有隐式删除/重排原文、没有自动开启模型任务。跨页选择和一键撤销暂未实现；用户可再拆合已生成块，仍不会复活旧事实。复杂嵌套或反向重叠拒绝并提示缩小范围。

## API

同一 /ontology/reviews/{review_id} 下（继承原认证）：

- POST /chunk-edits/preview：{expected_layout_revision:0,chunks:[{chunk_id:"c1",expected_revision:0},{chunk_id:"c2",expected_revision:0}]}。需相邻、按当前顺序、非锁定。返回 text, source_segments, preview_hash, layout_revision, offset。
- POST /chunk-edits：同样的 chunks 和 expected_layout_revision，加 preview_hash、cuts（严格递增 Unicode codepoint 偏移）。空 cuts 合并多个块；单块必须给切分点。返回 retired_chunk_ids、new_chunk_ids、retained_chunk_ids、replacement_chunk_ids、layout_revision、total、offset。
- GET /chunk-edits?offset=0&limit=20：修订历史。
- 原 GET /chunks 额外返回 layout_revision；review session 仍以 chunk_ids 表示有效布局，首次编辑保存 native_chunk_ids 作为原生快照。
- 原 match/apply-profile/confirm/extract/jobs/fusion/graph 直接读取有效布局。退役抽取历史仍可由原 extraction-history 或 attempts/{id} 查询；不属于当前事实。导出使用完整当前有效布局，不允许过期 snapshot_id。

新增两张表在原本体 SQLite 中：review_chunk_derivations（不可变切片配方，仅原块 ID、偏移、指纹、明确分隔符，不复制文本），review_layout_edits（版本、退役/新增/保留 ID 与 revision）。依旧使用同一个 Runtime 和原 review/extraction/job/graph 服务。没有新的分块模型、向量库或独立文档存储。

## 原文证据

每次读取人工块从原 LightRAG text_chunks 重新取原块，校验快照、归属、指纹及切片范围。原生已验证同一解析文本的位置可用于去除确切一致的重叠文本；原块本身连续或已验证文档位置连续时不插入分隔符。无可靠坐标时保留原切片并加入明确的人工换行，不推测或模糊删除重叠。此分隔符不作证据，引用不能横跨人工接缝；已验证连续的原文切片可跨界引用。source_segments 保存派生块偏移、原块偏移、原块 ID/指纹、可用原 sidecar（只说明原块级元数据，不伪造精确页坐标）。事实级 native_source_spans 映射回原块；整体连续且可信时另保留 document_spans。JSON 与 RDF 均保留上述来源映射。生成的多模态描述和空块不可重分块。

## 验收

现有原文档管理、Dialog、Button、Textarea、Table、Axios 和分页复用；新增业务交互面板在 0013 补丁。后端单元/契约：拆合、重复拆合、Unicode、重叠、人工接缝证据、保留原事实、旧事实退出导出、历史、当前任务拒绝、过期预览、token 上限、源变化、文档自动任务。公开 CI 运行实际 SQLite、FAISS、RDFLib 与 FastAPI，模型和原文存储为受控替身。实际私有 LightRAG 完整构建、浏览器、真实 LLM 及离线镜像尚未验证。初次后端回归 134 项通过（46827617786）。最终代码回归 [46828397383](https://github.com/Wavelet010/unstructToOnto/actions/runs/46828397383)：138 passed, 244 warnings in 13.48s；adapter-tests 与 trustgraph-source-check 均成功。

下一步：先实际构建运行与浏览器验收；再考虑跨页选区、一键撤销作为新修订、上下文匹配/LLM 精排和跨块事实补全。不要以任意文字改写或伪造来源作为人工分块功能。
