"""Use the native LightRAG extract-role queue with frozen M4 inputs."""
import asyncio
import logging
from starlette.concurrency import run_in_threadpool
from .chunks import DocumentNotReady, DocumentNotFound
from .review_registry import ReviewConflict, ReviewNotFound, fingerprint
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

    def model_config(self):
        cfg = self.rag.get_llm_role_config("extract") if hasattr(self.rag,"get_llm_role_config") else {}
        # Deliberately omit host and credentials/provider metadata.
        return {"role":"extract","binding":cfg.get("binding"),"model":cfg.get("model") or getattr(self.rag,"llm_model_name",None)}

    def model(self):
        func = getattr(self.rag,"role_llm_funcs",{}).get("extract")
        if func is None:
            raise ModelUnavailable("Configure LightRAG extract role LLM")
        return func

    def prompt(self, chunk, assignment, candidates=None, *, preview=False):
        cfg = self.rag.get_llm_role_config("extract") if hasattr(self.rag,"get_llm_role_config") else {}
        options = (cfg.get("metadata") or {}).get("provider_options") or {}
        context = options.get("num_ctx") if cfg.get("binding") == "ollama" else None
        output = options.get("num_predict")
        budget = None
        if type(context) is int and context > 0:
            reserve = output if type(output) is int and output > 0 else min(4096, max(256, context // 4))
            budget = max(1, context - reserve - min(256, context // 16))
        return compile_prompt(chunk,assignment,candidates,getattr(self.rag,"tokenizer",None),
                              preview=preview,context_budget=budget)

    async def invoke_model(self, func, prompt, chunk, assignment):
        try:
            # Original queue-managed role, not the unwrapped base LLM. No
            # extra cache for unvalidated model responses.
            raw = await func(prompt["user_prompt"],system_prompt=prompt["system_prompt"],stream=False)
        except Exception as exc:
            logger.warning("Extraction model call failed (%s)",type(exc).__name__)
            raise ModelUnavailable("Extraction model call failed: " + type(exc).__name__) from exc
        return parse_result(raw,chunk,assignment)

    async def chunk_prompt(self, review_id, chunk_id):
        session, rows, records = await self.reviews.load(review_id,[chunk_id])
        await self.reviews.scope(session)
        record = records[0]
        if record["state"] not in ("draft","confirmed") or not record["assignment"]:
            raise ReviewConflict("Select a nonempty assignment before preview")
        await self.reviews.call("validate_record_profile",review_id,chunk_id,record["revision"])
        prompt = self.prompt(rows[0],record["assignment"],record["candidates"],preview=True)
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
            preparation_error = None
            if record["state"] == "confirmed":
                try:
                    if func is None:
                        func = self.model()
                    prompt = self.prompt(chunk,record["assignment"],record["candidates"])
                    prompts[item.chunk_id] = prompt
                except (ExtractionInputError, ModelUnavailable) as exc:
                    preparation_error = str(exc)[:4000]
            details = {"document_id":session["document_id"],"source_revision":session["source_revision"],
                       "source_fingerprint":record["source_fingerprint"],
                       "source":{"file_path":chunk.get("file_path"),"chunk_order_index":chunk.get("chunk_order_index"),
                                 "heading_breadcrumb":chunk.get("heading_breadcrumb"),"sidecar":chunk.get("sidecar"),
                                 "kind":"parsed_chunk_content"},
                       "profile":record["assignment"]["profile"] if record["assignment"] else None,
                       "ontology_scope":session["scope"],"model":model if prompt else None,
                       "prompt_hash":prompt["prompt_hash"] if prompt else None,
                       "example_ids":prompt["example_ids"] if prompt else [],
                       "result":None,"error":preparation_error,
                       "reextract_mode":getattr(request,"reextract_mode",None),
                       "phase":"failed" if preparation_error else ("queued" if prompt else "skipped")}
            for key in ("parsed_source_span","section_id","parent_section_id","chunking_strategy","event_part","event_parts","source_segments"):
                if key in chunk:
                    details["source"][key]=chunk[key]
            details["execution_key"] = fingerprint({"prompt":details["prompt_hash"],"model":details["model"],
                                                     "contract":"m5-evidence-jsonl-v1"})
            prepared.append((record,details))
        await self.reviews.assert_source(session,rows)
        reserved = await self.call("begin",review_id,prepared,request.force or getattr(request,"reextract_mode",None) is not None,request.allow_partial,independent)
        return session,rows,records,model,func,prompts,reserved

    async def prepare_queue(self,review_id,request,*,independent=True):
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
        return await self.prepare_run(review_id,request,independent=independent)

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
            except ReviewNotFound:
                return {**attempt,"state":"stale","error":"Document or extraction source was deleted"}
            except (DocumentNotReady,DocumentNotFound,ReviewConflict) as exc:
                try:
                    return await self.call("finish",review_id,aid,"stale",error=str(exc))
                except ReviewNotFound:
                    return {**attempt,"state":"stale","error":"Document or extraction source was deleted"}
            except asyncio.CancelledError:
                await asyncio.shield(self.call("finish",review_id,aid,"failed",error="Request cancelled"))
                raise
            except InvalidExtraction as exc:
                return await self.call("finish",review_id,aid,"failed",error=str(exc)[:4000],diagnostics=exc.diagnostics)
            except (ModelUnavailable,ExtractionInputError) as exc:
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
