"""Use the native LightRAG extract-role queue with frozen M4 inputs."""
import asyncio
import logging
import inspect
import os
import time
from starlette.concurrency import run_in_threadpool
from .chunks import DocumentNotReady
from .review_registry import ReviewConflict, fingerprint
from .extraction_prompt import compile_prompt, ExtractionInputError
from .extraction_result import parse_result, InvalidExtraction

logger = logging.getLogger(__name__)


class ModelUnavailable(RuntimeError):
    pass


class ExtractionService:
    def __init__(self, rag, review_service, registry):
        self.rag = rag
        self.reviews = review_service
        self.registry = registry

    async def call(self, method, *args, **kwargs):
        return await run_in_threadpool(lambda: getattr(self.registry,method)(*args,**kwargs))

    def role_config(self):
        return self.rag.get_llm_role_config("extract") if hasattr(self.rag, "get_llm_role_config") else {}

    def model_config(self):
        cfg = self.role_config()
        # Deliberately omit host and credentials/provider metadata.
        model = cfg.get("model") or getattr(self.rag, "llm_model_name", None)
        result = {"role": "extract", "binding": cfg.get("binding"), "model": model}
        name = (model or "").lower().rsplit("/", 1)[-1]
        # Original hybrid Qwen3 tags (including qwen3:8b) support nonthinking
        # extraction. Leave other model families/providers unchanged.
        if (cfg.get("binding") == "ollama" and name.split(":", 1)[0] == "qwen3"
                and os.getenv("EXTRACT_DISABLE_THINKING", "true").lower() in ("1", "true", "yes", "on")):
            result["thinking"] = "off"
        return result

    @staticmethod
    def ollama_think_supported():
        # Offline base images can have older Ollama Python SDKs. Never send an
        # unsupported keyword; the prompt also carries the Qwen3 soft switch.
        try:
            from ollama import AsyncClient
            return "think" in inspect.signature(AsyncClient.chat).parameters
        except (ImportError, AttributeError, TypeError, ValueError):
            return False

    def model(self):
        func = getattr(self.rag,"role_llm_funcs",{}).get("extract")
        if func is None:
            raise ModelUnavailable("Configure LightRAG extract role LLM")
        return func

    def prompt(self, chunk, assignment, candidates=None):
        return compile_prompt(chunk, assignment, candidates, getattr(self.rag, "tokenizer", None),
                              disable_thinking=self.model_config().get("thinking") == "off")

    async def invoke_model(self, func, prompt, chunk, assignment):
        started = time.monotonic()
        cfg = self.role_config()
        model = self.model_config()
        kwargs = {"system_prompt": prompt["system_prompt"], "stream": False}
        if model.get("thinking") == "off" and self.ollama_think_supported():
            kwargs["think"] = False
        try:
            # Keep the native queue and its concurrency/timeout management.
            # Non-streaming completion avoids releasing a queue slot before
            # the model has actually finished generating its JSONL response.
            raw = await func(prompt["user_prompt"], **kwargs)
        except Exception as exc:
            elapsed = round(time.monotonic() - started, 1)
            kind = type(exc).__name__
            logger.warning("Extraction model call failed (%s), model=%s elapsed=%ss timeout=%s",
                           kind, model.get("model"), elapsed, cfg.get("timeout"))
            if isinstance(exc, TimeoutError) or kind in ("ReadTimeout", "ConnectTimeout",
                    "WriteTimeout", "PoolTimeout", "APITimeoutError", "WorkerTimeoutError",
                    "HealthCheckTimeoutError", "TimeoutException"):
                timeout = cfg.get("timeout")
                budget = f"，抽取角色超时配置 {timeout}s" if timeout is not None else ""
                raise ModelUnavailable(
                    f"模型请求超时（{kind}，等待约 {elapsed}s{budget}）。"
                    "请检查模型服务负载及显存/内存；本地 Ollama 建议 EXTRACT_MAX_ASYNC_LLM=1，"
                    "必要时调整 EXTRACT_LLM_TIMEOUT 后重建容器，再重试当前块。"
                ) from exc
            raise ModelUnavailable("Extraction model call failed: " + kind) from exc
        return parse_result(raw, chunk, assignment)

    async def chunk_prompt(self, review_id, chunk_id):
        session, rows, records = await self.reviews.load(review_id,[chunk_id])
        await self.reviews.scope(session)
        record = records[0]
        if record["state"] not in ("draft","confirmed") or not record["assignment"]:
            raise ReviewConflict("Select a nonempty assignment before preview")
        await self.reviews.call("validate_record_profile",review_id,chunk_id,record["revision"])
        prompt = self.prompt(rows[0],record["assignment"],record["candidates"])
        return {"review_id":review_id,"chunk_id":chunk_id,"review_revision":record["revision"],
                "model":self.model_config(),**prompt}

    async def profile_trial(self, profile_id, request):
        # Frozen historical profile preview is valid for an isolated experiment,
        # even if its active version was replaced. Never creates document facts.
        profile = await run_in_threadpool(self.reviews.registry.profiles.preview,profile_id,request.version)
        cfg = profile["config"]
        assignment = {"selected_schema":profile["selected_schema"],"selections":cfg["ontologies"],
                      "profile":{"profile_id":profile_id,"version":profile["version"]},
                      "extraction_instruction":cfg["extraction_instruction"],
                      "exclusion_instruction":cfg["exclusion_instruction"],"examples":cfg["examples"]}
        chunk = {"content":request.text}
        prompt = self.prompt(chunk,assignment)
        response = {"trial":True,"profile":assignment["profile"],"model":self.model_config(),"prompt":prompt}
        if not request.preview_only:
            response["result"] = await self.invoke_model(self.model(),prompt,chunk,assignment)
        return response

    async def profile_draft_trial(self, request):
        # Isolated trial against an unsaved draft config without publishing a new version.
        from .profile_validation import validate_profile, selected_schema
        ids = sorted({o.ontology_id for o in request.config.ontologies})
        schemas = await run_in_threadpool(self.reviews.registry.ontologies.active_snapshot, ids)
        mapped = {s["ontology_id"]: s for s in schemas}
        validate_profile(request.config, mapped)
        cfg = request.config.model_dump(mode="json")
        assignment = {"selected_schema": selected_schema(request.config, mapped),
                      "selections": cfg["ontologies"],
                      "profile": None,
                      "extraction_instruction": cfg["extraction_instruction"],
                      "exclusion_instruction": cfg["exclusion_instruction"],
                      "examples": cfg["examples"]}
        chunk = {"content": request.text}
        prompt = self.prompt(chunk, assignment)
        response = {"trial": True, "draft": True, "model": self.model_config(), "prompt": prompt}
        if not request.preview_only:
            response["result"] = await self.invoke_model(self.model(), prompt, chunk, assignment)
        return response

    async def prepare_run(self, review_id, request, *, independent=False):
        ids = [item.chunk_id for item in request.chunks]
        session, rows, records = await self.reviews.load(review_id,ids)
        await self.reviews.scope(session)
        if not request.allow_partial and not (await self.call("readiness",review_id))["ready"]:
            raise ReviewConflict("Confirm or skip all document chunks before formal extraction")
        prepared, prompts = [], {}
        model = self.model_config()
        func = None
        for item, chunk, record in zip(request.chunks,rows,records):
            if item.expected_revision != record["revision"]:
                raise ReviewConflict("Review revision changed")
            if record["state"] not in ("confirmed","skipped"):
                raise ReviewConflict("Chunk not confirmed or skipped")
            prompt = None
            if record["state"] == "confirmed":
                if func is None:
                    func = self.model()
                prompt = self.prompt(chunk,record["assignment"],record["candidates"])
                prompts[item.chunk_id] = prompt
            details = {"document_id":session["document_id"],"source_revision":session["source_revision"],
                       "source_fingerprint":record["source_fingerprint"],
                       "source":{"file_path":chunk.get("file_path"),"chunk_order_index":chunk.get("chunk_order_index"),
                                 "heading_breadcrumb":chunk.get("heading_breadcrumb"),"sidecar":chunk.get("sidecar"),
                                 "kind":"parsed_chunk_content"},
                       "profile":record["assignment"]["profile"] if record["assignment"] else None,
                       "ontology_scope":session["scope"],"model":model if prompt else None,
                       "prompt_hash":prompt["prompt_hash"] if prompt else None,
                       "example_ids":prompt["example_ids"] if prompt else [],
                       "result":None,"error":None,"phase":"queued" if prompt else "skipped"}
            for key in ("parsed_source_span","section_id","parent_section_id","chunking_strategy","event_part","event_parts","source_segments"):
                if key in chunk:
                    details["source"][key]=chunk[key]
            details["execution_key"] = fingerprint({"prompt":details["prompt_hash"],"model":details["model"],
                                                     "contract":"m5-evidence-jsonl-v1"})
            prepared.append((record,details))
        await self.reviews.assert_source(session,rows)
        reserved = await self.call("begin",review_id,prepared,request.force,request.allow_partial,independent)
        return session,rows,records,model,func,prompts,reserved

    async def prepare_queue(self,review_id,request):
        from .review_models import MatchBatch, ReviewBatchAction, ChunkRevision
        ids=[item.chunk_id for item in request.chunks]
        session,_,records=await self.reviews.load(review_id,ids)
        for item,record in zip(request.chunks,records):
            if item.expected_revision!=record["revision"]:
                raise ReviewConflict("Chunk revision changed; refresh")
            if record["state"]=="pending" and session["config"]["mode"]!="full":
                raise ReviewConflict("Match or manually choose a strategy for pending chunks first")
        pending=[ChunkRevision(chunk_id=r["chunk_id"],expected_revision=r["revision"]) for r in records if r["state"]=="pending"]
        # Use exactly the revisions acknowledged by the request or our own CAS writes.
        # Never silently adopt another user's concurrent changes.
        selected={r["chunk_id"]:r for r in records}
        if pending:
            matched=await self.reviews.match(review_id,MatchBatch(chunks=pending))
            selected.update({r["chunk_id"]:r for r in matched})
        drafts=[ChunkRevision(chunk_id=r["chunk_id"],expected_revision=r["revision"]) for r in selected.values() if r["state"]=="draft"]
        if drafts:
            confirmed=await self.reviews.batch_action(review_id,ReviewBatchAction(chunks=drafts,action="confirm"))
            selected.update({r["chunk_id"]:r for r in confirmed})
        records=[selected[cid] for cid in ids]
        request=request.model_copy(update={"allow_partial":True,"chunks":[ChunkRevision(chunk_id=r["chunk_id"],
            expected_revision=r["revision"]) for r in records]})
        return await self.prepare_run(review_id,request,independent=True)

    async def run(self,review_id,request):
        return await self.execute_prepared(review_id,await self.prepare_run(review_id,request))

    async def execute_prepared(self,review_id,context):
        session,rows,records,model,func,prompts,reserved=context

        async def one(pair, chunk, record):
            attempt, execute = pair
            if not execute:
                return attempt
            aid = attempt["attempt_id"]
            try:
                # Recheck before the model and after the result; finish uses SQLite CAS.
                current = await self.reviews.final(review_id,chunk["chunk_id"])
                if current["review"]["revision"] != record["revision"]:
                    raise ReviewConflict("Review changed before model call")
                if self.model() is not func or self.model_config() != model:
                    raise ReviewConflict("Extract role changed before model call")
                if not await self.call("mark_submitted",review_id,aid):
                    return await self.call("detail",review_id,aid)
                result = await self.invoke_model(func,prompts[chunk["chunk_id"]],chunk,record["assignment"])
                await self.reviews.assert_source(session,[chunk])
                if self.model() is not func or self.model_config() != model:
                    raise ReviewConflict("Extract role changed during model call")
                return await self.call("finish",review_id,aid,"succeeded",result=result)
            except (DocumentNotReady,ReviewConflict) as exc:
                return await self.call("finish",review_id,aid,"stale",error=str(exc))
            except asyncio.CancelledError:
                await asyncio.shield(self.call("finish",review_id,aid,"failed",error="Request cancelled"))
                raise
            except (ModelUnavailable,InvalidExtraction,ExtractionInputError) as exc:
                return await self.call("finish",review_id,aid,"failed",error=str(exc)[:4000])
            except Exception as exc:
                logger.exception("Unexpected extraction failure")
                return await self.call("finish",review_id,aid,"failed",error="Unexpected error: "+type(exc).__name__)
        # Limit the request batch (model queue itself owns provider concurrency).
        # No background promise; results are persisted as each call finishes.
        return await asyncio.gather(*(one(pair,chunk,record) for pair,chunk,record in zip(reserved,rows,records)))

    async def current_page(self, review_id, offset, limit):
        session = await self.reviews.call("get",review_id)
        ids = session["chunk_ids"][offset:offset+limit]
        loaded, rows, records = await self.reviews.load(review_id,ids)
        if loaded.get("layout_revision",0)!=session.get("layout_revision",0):
            raise ReviewConflict("Chunk layout changed during result pagination; reload")
        await self.reviews.scope(session)
        results = await self.call("current",review_id,records)
        await self.reviews.assert_source(session,rows)
        return {"review_id":review_id,"total":len(session["chunk_ids"]),"offset":offset,"limit":limit,
                "chunks":[{"chunk_id":record["chunk_id"],"review_state":record["state"],
                           "review_revision":record["revision"],"current":result}
                          for record,result in zip(records,results)]}

    async def status(self, review_id):
        session = await self.reviews.call("get",review_id)
        await self.reviews.load(review_id,[])
        await self.reviews.scope(session)
        return await self.call("progress",review_id)
