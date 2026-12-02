# Comprehensive plan audit / M7 continuation

Audit baseline: 137675f69160614b783c20bb23f833e0b06138e2. Fixed LightRAG EDP 47f67ae9dd9c20542e4fb772cf8779b953c25c3a and official TrustGraph 62dc5b9a62d55253205c8dffc9fdf2e3ca75d9b3. No GPTONTO. This is a source and adapter-contract audit, not full native deployment certification. Review covered the module inventory, core adapter execution paths, selected upstream source definitions and UI patch chain. The entire private upstream, every dependency and all browser behavior have not been independently audited or executed.

## Original-plan traceability (after this continuation)

| Requirement | Code status | Remaining acceptance |
|---|---|---|
| Native upload, document manager, parsing, F/R/V/P/S | Original LightRAG pipeline and UI, native storage read bridge | Real PDF/DOCX/text parsing, original five strategy regression and persistence |
| Independent H hierarchical event mode | Added 0011, hybrid_chunking.py: native S headings + native R + native hard cap; retains leading text, positional ancestor tree, exact parsed span | Actual native import, long Chinese DOCX/PDF, repeated headings, unnumbered events, table handling; H is heading-bounded, not semantic event segmentation |
| TTL management and versioning | Native TG parsing + RDFLib, versioned original TTL in registry, UI | Complex OWL restrictions, multiple inheritance, cross-file references explicitly unsupported; real ontology sample |
| Text extraction presets | Versioned business rules, positive/negative examples, explicit scope, UI, isolated trial | Real prompt quality and usability |
| Dual recall, raw similarity, manual selection | Native EmbeddingFunc, original TG FAISS store, preset scoring, persisted suggestions | Real embedding, threshold calibration; matching presently uses raw chunk text, no optional contextual query/LLM rerank |
| Review lock, batch operations, strict/expand, reset | M4 plus strict bounds and generation fence repair, 0012 UI | Actual multi-user/browser interaction; old invalid strict assignments require reset |
| Upload chooses scope/strategy/review policy | Original upload + native track_id handoff; atomic local review/job creation | Native pipeline concurrency, failure/restart and upload end-to-end |
| Manual source chunk edit/split/merge | Missing; review range edits are not source edits | Immutable derived chunk revision with verified original span mapping; invalidate only affected decisions/attempts |
| Frozen schema/Few-shot/real model extraction | TG variable builder + mixed JSONL parser + original LightRAG extract role queue, evidence-aware prompt and validation | Actual LLM strict JSONL, context window and model quality |
| Evidence by entity/attribute/relation | Exact quote, local offsets, ambiguous matches; new optional verified parsed-document offsets in JSON/RDF | Raw file page/bbox provenance and semantic entailment not proven; generated drawings excluded |
| Same-document fusion and conflicts | Deterministic identity key, typed values, direction, multiple predicates, provenance | No fuzzy automatic identity merge; human merge/split and cross-document identity not implemented |
| Cross-block knowledge | Existing facts can merge by explicit identity keys | No new relationship inference across separate blocks or reference resolution; must not confuse fusion with cross-block extraction |
| JSON/TTL/graph | Shared snapshot, TG RDF conversion + RDFLib typed literals/reification, original Sigma UI | Actual render/layout/download, graph limits, integration target format |
| Document-wide automation and progress | Durable job/attempt records, batch execution and explicit retry/cancel/abandon | No autonomous crash recovery, no persisted worker/lease; timeout and multi-worker load tests |
| Offline deploy | Original Dockerfile/Compose/Bun/uv/entrypoint plus layer; staging, checksum and smoke | Actual image, container start, private source build and live model smoke |

Current source-level business flow is broadly aligned. H was missing before this audit; strict profile and decision lifecycle semantics were defects, not optional features. The H patch intentionally reuses S configuration persistence (strategy S with event_boundaries=true) rather than introducing a new native filename routing grammar. API/UI expose hierarchical_event and native chunks identify H; evidence offsets are Unicode codepoint offsets into parsed document text, not binary PDF/DOCX/page coordinates. H has no dedicated semantic event detector and no extra V/P fallback pipeline. Existing R and S remain available.

## Reuse and necessity audit

| Module group | Reused | New work and disposition |
|---|---|---|
| chunks/native_upload/upload_service | Original LightRAG doc_status/text_chunks/track_id/parser and upload route | Thin read bridge and versioned upload handoff necessary; no second document store or parser |
| hybrid_chunking + 0011 | Original S heading parser and section metadata, R splitter, hard guard, sidecar backfill | New positional event-boundary orchestration only; not a rewritten token splitter |
| trustgraph_core + sync script | 11 generated definition files from pinned TG, exact-source CI | Required transport-free packaging; no full TG service deployment, no new vector DB |
| ontology_schema/ontology_registry | TG parsing, RDFLib, SQLite | Full URI/version compatibility validation and application-specific TTL lifecycle necessary |
| ontology_index/profile_index | Native LightRAG EmbeddingFunc and TG InMemoryVectorStore/FAISS | Profile scoring is business logic not supplied by TG; duplicate FAISS search and per-scope cache still optimization candidates |
| profile_models/validation/registry | TG inheritance/domain matching and shared M3 validator | Business presets/versioning/positive and negative examples needed |
| review_scope/models/registry/service | Native chunks + M2/M3 indexes/validators | Persistent per-chunk decision and CAS needed; strict bound and decision generation now centralized |
| extraction_prompt/result/service/registry | TG variable builder, parse_jsonl, simplified parser, entity normalizer and LightRAG queue | Evidence/explicit IDs/typed scalar validation and versioned attempts needed; local prompt is not original TG deployed template |
| fusion/fusion_rdf/graph_projection | TG converter and provenance, RDFLib, original graph viewer | Explicit identity policy, conflict-aware facts and stable snapshot projection necessary; not a second graph database |
| job_*/upload_* | Existing services, original native role queues | Job-level orchestration/state required; not alternate model scheduler, but worker crash/restart protocol incomplete |
| runtime/routes | Original API registration and shared application runtime | Removed obsolete fallback constructors, centralized active ontology metadata snapshot, avoided reading TTL/profile data when not needed |
| UI patches | Original DocumentManager, API client, Dialog/Table/Button, shared OntologyScopeEditor and graph controls | New panels required for ontology workflow; create-review/upload scope selector still shareable, no separate SPA |
| deploy/scripts | Original Docker build/entrypoint/Compose/locks | Packaging and source pin verification, extra dependencies, offline gate necessary; no independent Docker stack |

Do not delete necessary domain separation merely to reduce file count. Registry/service/routes are separate persistence, orchestration and HTTP boundaries. No independently implemented document parser, tokenizer, semantic splitter, ANN database, LLM server, or graph rendering engine was found in the adapter. TG core is selected verified upstream code, not an unchanged whole TG deployment. New strict validation, profile scoring, identity merge policy, provenance and persistence are intentionally application-specific. Confirmed redundancy removed: fallback runtime factories; duplicate schema snapshot SQL; original TTL blobs loaded into metadata-only queries; unrelated profiles scanned while creating/uploading review. Remaining P1 redundancies: joint recall currently searches the same ontology store twice (but shares query embedding); index cache per version/scope combination can rebuild overlapping vectors; two scope/mode selection UI flows; old README historical "not yet implemented" statements consolidated. Do not add persistent ANN or another queue before measuring.

## This audit continuation

- 21bec4d: strict preset selection bounds, explicit reset, generation fencing for stale attempts.
- 5edead6: remove duplicate runtime construction and add four regression tests. CI 46824299054: 116 passed.
- 4e08524: H mode through native API and upload UI with original S/R reuse.
- 18a746e: verify parsed-source evidence mapping, JSON/RDF metadata, reject generated drawing sources in formal/automatic flow.
- 07f0892: H contract and evidence/auto protection tests; actual original H exercise added to offline image gate, not yet run. CI 46825552665: 126 passed.
- 9e9cc3c: reset UI; subsequent CI detected sequential patch context failure.
- 01599a3: shared active schema snapshot queries, metadata-only reads, no unnecessary preset scan; added regression.
- 7a0e151: fix reset patch Git context. Final code CI [46825954396](https://github.com/Wavelet010/unstructToOnto/actions/runs/46825954396): 127 passed, 222 warnings in 17.41s; both adapter and upstream-source jobs succeeded. Real new UI patch chain applies sequentially. Full private native H execution and browser remain unverified.

## Priority backlog and acceptance gates

P0 actual delivery (cannot claim production-ready until pass): run full private native checkout + all patches + TypeScript/Vite + original API import; real native F/R/V/P/S/H upload regression; offline image and network-disabled image gate; actual LLM/Embedding long Chinese DOCX/PDF smoke with human ground truth. Preserve sources, compare extracted classes/properties/relations precision, recall, invalid facts, evidence support, latency and memory. Test schema-version change, reset while model executes, native source replacement, export stale snapshots and restart interrupted tasks. No private source/model credentials in public logs. Current runtime lacks Docker/Bun and external Git DNS, no configured real model.

P0 missing core original feature: immutable manual chunk revise/split/merge. Do not mutate native text_chunks or fake source offsets; use original spans and immutable derived chunk plans, re-match only affected children, retain history and prevent older results from publishing. User-edited non-verbatim text must not count as original evidence. Add separate actual user-approved correction provenance if needed.

P1 extraction quality: optional LLM/reranker after real vector recall, preserve raw scores and manual override, token budget and failure fallback; contextual match input switch (raw/heading/verified native embedding text) not used as evidence; negative example ranking only when evaluated; semantic event/P table handling and cross-block relation proposals with multi-source evidence; human entity identity and disputed fact review; native job recovery leases and worker safety; large document and preset cache profiling.

P2 beyond original single-document baseline: cross-document identity reconciliation, explicit ontology mapping across TTL files, more OWL/SHACL constraints, persistent embedding cache keyed by source revision/model, retention/deletion policies. Native question-answering is not used by ontology extraction but original UI still retains it: prefer an ontology-only mode/hide optional original entry rather than deleting upstream machinery. No new Q&A features.

Current limitations: adapter public CI uses deterministic controlled embedding/model outputs for contractual verification; it executes actual FAISS/RDFLib/SQLite/FastAPI and patch tests, but not native private application, native model or actual browser. A test count is not an extraction accuracy metric. M7 remains open.


## 后续更新：M7 第五批人工分块

上述审计的人工分块 P0 业务缺口已补齐基础实现：当前 review 内原文切片的拆分、相邻合并、边界调整、预览、版本历史、可信原文证据映射以及局部结果失效；不修改 LightRAG 原存储。当前相同切片保留 ID 和结果，退役结果仅历史可查。限制：不允许自由改写原文、前端同页选择、无一键撤销；尚需实际私有 native 与浏览器验收。详见 [M7 人工分块](M7-manual-chunks.md)。最终代码 CI 46828397383 共 138 项通过（新增 11 项），原源码一致性与 UI 补丁链通过；下一步 P0 真实运行验收，P1 上下文匹配及 LLM 精排。
