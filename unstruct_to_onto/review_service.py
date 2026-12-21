"""Coordinate existing chunk, ontology and profile modules. No LLM extraction here."""
from starlette.concurrency import run_in_threadpool
from .chunks import review_document_snapshot, source_revision, read_prepared_chunk_ids, is_workbench_upload, DocumentNotReady
from .ontology_index import IncompatibleScope
from .ontology_registry import OntologyNotFound
from .profile_models import ProfileConfig
from .profile_validation import InvalidProfile
from .review_registry import ReviewConflict, ReviewNotFound, fingerprint, refs
from .review_scope import auto_selections, merge_selections, freeze_assignment, proposal, default_assignment
from . import manual_chunks


def expected_snapshot(session):
    s = session["source_revision"]
    return s["updated_at"], s["content_hash"], tuple(session.get("native_chunk_ids",session["chunk_ids"]))


def chunk_fingerprint(row):
    # Native original text and its source mapping, not the embedding text.
    data = {k: row.get(k) for k in (
        "chunk_id", "full_doc_id", "content", "chunk_text", "heading", "heading_breadcrumb",
        "sidecar", "chunk_order_index", "tokens", "file_path")}
    # Keep the legacy fingerprint for old chunks; new verified mappings are immutable inputs.
    for key in ("parsed_source_span", "section_id", "parent_section_id", "chunking_strategy", "event_part", "event_parts"):
        if key in row and (key == "parsed_source_span" or row.get("chunking_strategy") == "H"):
            data[key] = row[key]
    if "source_segments" in row:
        data["source_segments"]=row["source_segments"]
    return fingerprint(data)


def match_query_text(row, use_heading_context=False):
    """Build retrieval query text for vector matching only; never replaces source evidence."""
    content = row["content"]
    if use_heading_context:
        breadcrumb = (row.get("heading_breadcrumb") or "").strip()
        if breadcrumb:
            return f"{breadcrumb}\n{content}"
    return content


class ReviewService:
    def __init__(self, rag, registry, ontology_index, profile_index):
        self.rag = rag
        self.registry = registry
        self.ontology_index = ontology_index
        self.profile_index = profile_index

    async def call(self, method, *args, **kwargs):
        return await run_in_threadpool(lambda: getattr(self.registry, method)(*args, **kwargs))

    async def active(self, ids):
        return await run_in_threadpool(self.registry.profiles.eligible_snapshot, ids)

    async def create(self, doc_id, request):
        status, source = await review_document_snapshot(self.rag, doc_id)
        if not source[2] and not is_workbench_upload(status):
            raise InvalidProfile("Document has no prepared chunks")
        config = request.model_dump(mode="json")
        clone_from = config.pop("clone_from_review_id", None)
        config["ontology_ids"] = sorted(set(request.ontology_ids))
        schemas = await run_in_threadpool(self.registry.ontologies.active_snapshot, config["ontology_ids"])
        if any(not s["matchable"] for s in schemas):
            raise IncompatibleScope("Review scope contains incompatible ontology")
        if (await review_document_snapshot(self.rag, doc_id, source_revision_hint=source[0]))[1] != source:
            raise DocumentNotReady("Document changed during review creation")
        if clone_from:
            from .profile_models import OntologySelection
            def build_assignment(kept, mapped_schemas):
                return freeze_assignment([OntologySelection.model_validate(s) for s in kept],
                                         mapped_schemas, origin="manual_custom")
            return await self.call("create_with_clone", doc_id, source_revision(source),
                                   source[2], schemas, config, clone_from, build_assignment)
        return await self.call("create", doc_id, source_revision(source), source[2], schemas, config)

    async def load(self, review_id, ids):
        session = await self.call("get", review_id)
        if len(ids) != len(set(ids)):
            raise ReviewConflict("Duplicate chunk in batch")
        if not set(ids).issubset(session["chunk_ids"]):
            raise ReviewNotFound("Chunk not in review")
        rows = await self.read_rows(session,ids)
        records = await self.call("records", review_id, ids, expected_layout=session.get("layout_revision",0))
        for row, record in zip(rows, records):
            if record["source_fingerprint"] is not None and record["source_fingerprint"] != chunk_fingerprint(row):
                raise DocumentNotReady("Chunk source changed; create a new review")
        return session, rows, records

    async def read_rows(self, session, ids):
        if not set(ids).issubset(session["chunk_ids"]):
            raise ReviewConflict("Chunk layout changed; reload")
        native_ids=set(session.get("native_chunk_ids",session["chunk_ids"]))
        derived=[cid for cid in ids if cid not in native_ids]
        recipes=await self.call("recipes",session["review_id"],derived) if derived else {}
        required=list(dict.fromkeys(nid for cid in ids for nid in
            ([cid] if cid in native_ids else [p["native_chunk_id"] for p in recipes.get(cid,[])])))
        if any(cid not in native_ids and cid not in recipes for cid in ids):
            raise ReviewConflict("Derived chunk recipe missing")
        from .document_layout import parsed_id, parsed_row
        source_id=parsed_id(session)
        native_requested = [nid for nid in required if nid != source_id]
        original = await read_prepared_chunk_ids(
            self.rag, session["document_id"], native_requested,
            expected_snapshot=expected_snapshot(session),
        ) if native_requested else []
        if not required:
            _, source = await review_document_snapshot(
                self.rag, session["document_id"], source_revision_hint=expected_snapshot(session)[0],
            )
            if source != expected_snapshot(session):
                raise DocumentNotReady("Document changed since review creation")
        native={r["chunk_id"]:r for r in original}
        if source_id in required:
            native[source_id],_=await parsed_row(self.rag,session)
        fingerprints={cid:chunk_fingerprint(row) for cid,row in native.items()} if derived else {}
        return [native[cid] if cid in native_ids else manual_chunks.row_for(cid,recipes[cid],native,
                lambda row:fingerprints[row["chunk_id"]],getattr(self.rag,"tokenizer",None)) for cid in ids]

    async def document_source(self,review_id):
        from .document_layout import parsed_row
        session=await self.call("get",review_id)
        expected = expected_snapshot(session)
        status, source = await review_document_snapshot(
            self.rag, session["document_id"], source_revision_hint=expected[0],
        )
        if source == expected and not source[2] and status.get("status") != "processed":
            return {"requires_preparation": True, "layout_revision": session.get("layout_revision", 0)}
        row,_=await parsed_row(self.rag,session)
        return {"text":row["content"],"source_hash":chunk_fingerprint(row),
                "layout_revision":session.get("layout_revision",0)}

    async def edit_source_range(self,review_id,request):
        from .document_layout import parsed_row, range_recipe
        session=await self.call("get",review_id)
        if session.get("layout_revision",0)!=request.expected_layout_revision:
            raise ReviewConflict("Chunk layout changed; reload")
        row,_=await parsed_row(self.rag,session)
        fp=chunk_fingerprint(row)
        if fp!=request.source_hash:
            raise ReviewConflict("Parsed source changed; reload")
        records=[]
        index=None
        if request.chunk:
            _,_,records=await self.load(review_id,[request.chunk.chunk_id])
            self.check_revision(records[0],request.chunk.expected_revision)
            if request.operation=="add":
                index=session["chunk_ids"].index(request.chunk.chunk_id)+1
                records=[]
        recipes=[] if request.operation=="remove" else [(None,range_recipe(row,fp,request.start,request.end,self.rag))]
        latest,_=await parsed_row(self.rag,session)
        if chunk_fingerprint(latest)!=fp:
            raise ReviewConflict("Parsed source changed; reload")
        return await self.call("replace_layout",review_id,request.expected_layout_revision,records,recipes,fp,
                               insert_index=index)

    async def rechunk(self,review_id,request):
        from .document_layout import parsed_row, rechunk_recipes
        session=await self.call("get",review_id)
        if session.get("layout_revision",0)!=request.expected_layout_revision:
            raise ReviewConflict("Chunk layout changed; reload")
        row,doc=await parsed_row(self.rag,session)
        fp=chunk_fingerprint(row)
        if fp!=request.source_hash:
            raise ReviewConflict("Parsed source changed; reload")
        records=await self.call("records",review_id,session["chunk_ids"],expected_layout=request.expected_layout_revision)
        recipes=await rechunk_recipes(self.rag,row,doc,fp,request)
        latest,_=await parsed_row(self.rag,session)
        if chunk_fingerprint(latest)!=fp:
            raise ReviewConflict("Parsed source changed during chunking")
        return await self.call("replace_layout",review_id,request.expected_layout_revision,records,
            [(None,r) for r in recipes],fp,strategy=request.model_dump(exclude={"expected_layout_revision","source_hash"}))

    async def edit_preview(self, review_id, request):
        ids=[c.chunk_id for c in request.chunks]
        session,rows,records=await self.load(review_id,ids)
        await self.scope(session)
        if session.get("layout_revision",0)!=request.expected_layout_revision:
            raise ReviewConflict("Chunk layout changed; reload")
        start=session["chunk_ids"].index(ids[0])
        if session["chunk_ids"][start:start+len(ids)]!=ids:
            raise InvalidProfile("Select adjacent chunks in document order")
        for item,record in zip(request.chunks,records):
            self.check_revision(record,item.expected_revision)
        text,mappings=manual_chunks.combine(rows,chunk_fingerprint)
        preview_hash=fingerprint([session.get("layout_revision",0),ids,
            [r["revision"] for r in records],[chunk_fingerprint(r) for r in rows],text,mappings])
        return session,rows,records,{"text":text,"source_segments":mappings,"preview_hash":preview_hash,
                                    "layout_revision":session.get("layout_revision",0),"offset":start}

    async def preview_edit(self, review_id, request):
        return (await self.edit_preview(review_id,request))[3]

    async def apply_edit(self, review_id, request):
        session,rows,records,preview=await self.edit_preview(review_id,request)
        if preview["preview_hash"]!=request.preview_hash:
            raise ReviewConflict("Preview changed; refresh before applying")
        if len(rows)==1 and not request.cuts:
            raise InvalidProfile("Split one chunk or select multiple adjacent chunks to merge")
        recipes=manual_chunks.partition(preview["text"],preview["source_segments"],request.cuts)
        # Keep unchanged selected chunks (including confirmed facts). Never
        # resurrect IDs retired by an earlier edit.
        remaining=[(row["chunk_id"],manual_chunks.recipe_for(row,chunk_fingerprint)) for row in rows]
        replacements=[]
        for recipe in recipes:
            match=next((i for i,(_,old) in enumerate(remaining) if old==recipe),None)
            retained=remaining.pop(match)[0] if match is not None else None
            replacements.append((retained,recipe))
        if [cid for cid,_ in replacements]==[row["chunk_id"] for row in rows]:
            raise InvalidProfile("No chunk boundaries changed")
        await self.assert_source(session,rows)
        return await self.call("replace_layout",review_id,request.expected_layout_revision,records,replacements,request.preview_hash)

    async def scope(self, session, include_profiles=False):
        return await self.call("frozen_scope", session, include_profiles)

    async def assert_source(self, session, rows):
        ids = [row["chunk_id"] for row in rows]
        latest = await self.read_rows(session,ids)
        if [chunk_fingerprint(row) for row in latest] != [chunk_fingerprint(row) for row in rows]:
            raise DocumentNotReady("Chunk changed during review operation")

    @staticmethod
    def check_revision(record, expected, *, unlocking=False):
        if record["revision"] != expected:
            raise ReviewConflict("Chunk revision changed; reload")

    async def page(self, review_id, offset, limit):
        session = await self.call("get", review_id)
        ids = session["chunk_ids"][offset:offset + limit]
        loaded, rows, records = await self.load(review_id, ids)
        if loaded.get("layout_revision",0)!=session.get("layout_revision",0):
            raise ReviewConflict("Chunk layout changed during pagination; reload")
        # Source text is returned from native storage, not duplicated in SQLite.
        return {"review_id": review_id, "layout_revision":session.get("layout_revision",0), "total": len(session["chunk_ids"]),
                "offset": offset, "limit": limit,
                "chunks": [{"chunk": row, "review": record} for row, record in zip(rows, records)]}

    async def match(self, review_id, request):
        ids = [c.chunk_id for c in request.chunks]
        session, rows, records = await self.load(review_id, ids)
        for item, record in zip(request.chunks, records):
            self.check_revision(record, item.expected_revision)
            if not request.replace_existing and (record["state"] in ("confirmed", "skipped") or (
                    record["assignment"] and record["assignment"]["origin"].startswith("manual"))):
                raise ReviewConflict("Reset the manual or confirmed decision before rematching")
        config = session["config"]
        mode=config["mode"]
        schemas, profiles = await self.scope(session, include_profiles=mode not in ("full","subset"))
        mapped = {s["ontology_id"]: s for s in schemas}
        config = session["config"]
        direct=mode=="full" or (mode=="profile_default" and not profiles)
        fixed = config.get("fixed_profile") if mode == "full" else None
        fixed_assignment = None
        if fixed:
            profile = await self.call("get_profile", review_id, fixed)
            # Whole-document preset means exactly its selected schema; an expand
            # preset must not trigger per-chunk vector matching in this mode.
            cfg = ProfileConfig.model_validate(profile["config"])
            fixed_assignment = freeze_assignment(cfg.ontologies, mapped, profile, origin="automatic_fixed")
        indexed = None if direct else await self.ontology_index._index(schemas)
        use_heading = bool(config.get("use_heading_context"))
        query_texts = [match_query_text(row, use_heading) for row in rows]
        # One batched query call, one vector per native chunk, reused across both paths.
        nonblank = [i for i, row in enumerate(rows) if row["content"].strip()]
        queries = [None]*len(rows)
        if not direct and nonblank:
            vectors = await self.ontology_index.embedding.vectors([query_texts[i] for i in nonblank], "query")
            for i, vector in zip(nonblank, vectors):
                queries[i] = vector
        updates = []
        for row, qtext, record, query in zip(rows, query_texts, records, queries):
            if not row["content"].strip():
                record.update(state="skipped", source_fingerprint=chunk_fingerprint(row),
                              candidates=None, proposal=None, assignment=None)
                updates.append((record["revision"], record, False))
                continue
            ontology = {"candidates":[],"subsets":[],"selection_status":"not_requested"} if direct else await self.ontology_index.match(schemas, qtext,
                config["ontology_top_k"], config["ontology_threshold"], query=query, indexed=indexed)
            preset = {"candidates":[],"selection_status":"not_requested"} if direct or mode=="subset" else await self.profile_index.match(schemas, profiles, qtext,
                config["profile_top_k"], config["profile_threshold"], query=query, ontology_store=indexed[0])
            proposed = fixed_assignment if fixed_assignment is not None else proposal(ontology, preset, profiles, mapped, config)
            record.update(state="draft" if proposed else "pending",
                source_fingerprint=chunk_fingerprint(row),
                candidates={"ontology": ontology, "profiles": preset, "eligible_profiles": refs(profiles)},
                proposal=proposed, assignment=proposed)
            updates.append((record["revision"], record, False))
        await self.assert_source(session, rows)
        return await self.call("save", review_id, updates, expected_profiles=None if mode in ("full","subset") else refs(profiles),
                               require_profiles=[fixed] if fixed else [])

    async def profile_assignment(self, review_id, record, ref, selections, schemas, profile=None):
        profile = profile if profile is not None else await self.call("get_profile", review_id, ref)
        cfg = ProfileConfig.model_validate(profile["config"])
        expanded = False
        if selections is None:
            selections = cfg.ontologies
            if cfg.scope_policy == "expand" and record["candidates"]:
                selections = merge_selections(selections,
                    auto_selections(record["candidates"]["ontology"], schemas))
                expanded = True
        return freeze_assignment(selections, schemas, profile,
                                 origin="manual_profile", expanded=expanded)

    async def action(self, review_id, chunk_id, request):
        session, rows, records = await self.load(review_id, [chunk_id])
        record = records[0]
        action = request.action
        mode=session["config"]["mode"]
        if not request.extraction_override and mode=="full" and (action in ("profile","custom","ontology","recommended_profile") or
                              (action == "default" and session["config"].get("fixed_profile"))):
            raise InvalidProfile("Full-schema mode uses the default full scope; change strategy to edit subsets")
        if not request.extraction_override and mode=="subset" and action in ("profile","recommended_profile"):
            raise InvalidProfile("Subset mode does not select presets; change strategy first")
        self.check_revision(record, request.expected_revision, unlocking=action == "unlock")
        schemas, _ = await self.scope(session)
        mapped = {s["ontology_id"]: s for s in schemas}
        required = []
        if action == "profile":
            ref = request.profile.model_dump(mode="json")
            record["assignment"] = await self.profile_assignment(review_id, record, ref, request.selections, mapped)
            required.append(ref)
            record["state"] = "draft"
        elif action == "default":
            record["assignment"] = default_assignment(mapped,session["config"],origin="manual_default")
            record["state"] = "draft"
        elif action == "custom":
            record["assignment"] = freeze_assignment(request.selections, mapped, origin="manual_custom")
            record["state"] = "draft"
        elif action == "ontology":
            candidates = record["candidates"]
            if mode == "profile_default" and (not candidates or
                    candidates["ontology"].get("selection_status") == "not_requested"):
                config = session["config"]
                ontology = await self.ontology_index.match(schemas,
                    match_query_text(rows[0], config.get("use_heading_context", False)),
                    config["ontology_top_k"], config["ontology_threshold"])
                candidates = {**(candidates or {"profiles": {"candidates": []}, "eligible_profiles": []}),
                              "ontology": ontology}
                record["candidates"] = candidates
            if not candidates:
                raise ReviewConflict("Match the chunk before adopting ontology candidates")
            selections = auto_selections(candidates["ontology"], mapped)
            if not selections:
                raise ReviewConflict("No usable ontology candidates; select manually or skip")
            record["assignment"] = freeze_assignment(selections, mapped, origin="manual_ontology")
            record["state"] = "draft"
        elif action == "recommended_profile":
            candidates = record["candidates"]
            winner = next((c for c in candidates["profiles"]["candidates"] if c["above_threshold"]), None) if candidates else None
            if not winner:
                raise ReviewConflict("No recommended profile; select an authorized profile manually")
            ref = {"profile_id": winner["profile_id"], "version": winner["version"]}
            record["assignment"] = await self.profile_assignment(review_id, record, ref, None, mapped)
            required.append(ref)
            record["state"] = "draft"
        elif action == "auto":
            record["assignment"] = record["proposal"]
            record["state"] = "draft" if record["proposal"] else "pending"
            if record["assignment"] and record["assignment"]["profile"]:
                required.append(record["assignment"]["profile"])
        elif action == "reset":
            record.update(state="pending", candidates=None, proposal=None, assignment=None)
        elif action == "skip":
            record.update(state="skipped", assignment=None)
        elif action == "confirm":
            if record["state"] != "draft" or not record["assignment"]:
                raise ReviewConflict("Only a nonempty draft assignment can be confirmed")
            record["state"] = "confirmed"
            if record["assignment"]["profile"]:
                required.append(record["assignment"]["profile"])
        elif action == "lock":
            if record["state"] not in ("confirmed", "skipped"):
                raise ReviewConflict("Confirm or skip before locking")
            record["locked"] = True
        elif action == "unlock":
            record["locked"] = False
        if action in ("custom", "ontology") and (request.extraction_override or mode in ("subset", "profile_default")):
            record["assignment"]["extraction_instruction"] = session["config"].get("default_prompt", "")
        record["source_fingerprint"] = chunk_fingerprint(rows[0])
        await self.assert_source(session, rows)
        saved = await self.call("save", review_id, [(request.expected_revision, record, action == "unlock")],
                                require_profiles=required, require_idle=request.extraction_override)
        return saved[0]

    async def apply_profile(self, review_id, request):
        ids = [c.chunk_id for c in request.chunks]
        session, rows, records = await self.load(review_id, ids)
        if session["config"]["mode"] in ("full","subset"):
            raise InvalidProfile("Change to preset matching mode before applying presets")
        for item, record in zip(request.chunks, records):
            self.check_revision(record, item.expected_revision)
        schemas, _ = await self.scope(session)
        mapped = {s["ontology_id"]: s for s in schemas}
        ref = request.profile.model_dump(mode="json")
        profile = await self.call("get_profile", review_id, ref)
        updates = []
        for row, record in zip(rows, records):
            record.update(state="draft", source_fingerprint=chunk_fingerprint(row),
                assignment=await self.profile_assignment(review_id, record, ref, None, mapped, profile=profile))
            updates.append((record["revision"], record, False))
        await self.assert_source(session, rows)
        return await self.call("save", review_id, updates, require_profiles=[ref])

    async def batch_action(self, review_id, request):
        ids = [c.chunk_id for c in request.chunks]
        session, rows, records = await self.load(review_id, ids)
        await self.scope(session)
        updates = []
        required = []
        seen_profiles = set()
        for item, row, record in zip(request.chunks, rows, records):
            self.check_revision(record, item.expected_revision)
            if request.action == "confirm":
                if record["state"] != "draft" or not record["assignment"]:
                    raise ReviewConflict(f"Chunk {record['chunk_id']} must be a nonempty draft to confirm")
                record["state"] = "confirmed"
                if record["assignment"].get("profile"):
                    ref = record["assignment"]["profile"]
                    key = (ref["profile_id"], ref["version"])
                    if key not in seen_profiles:
                        seen_profiles.add(key)
                        required.append(ref)
            else:
                record.update(state="skipped", assignment=None)
            record["source_fingerprint"] = chunk_fingerprint(row)
            updates.append((item.expected_revision, record, False))
        await self.assert_source(session, rows)
        return await self.call("save", review_id, updates, require_profiles=required)

    async def confirm_auto(self, review_id):
        from .extraction_prompt import source_text, ExtractionInputError
        session = await self.call("get", review_id)
        await self.scope(session)
        ids = session["chunk_ids"]
        confirmed = 0
        for offset in range(0, len(ids), 50):
            batch_ids = ids[offset:offset + 50]
            _, rows, records = await self.load(review_id, batch_ids)
            updates = []
            required = []
            seen_profiles = set()
            for row, record in zip(rows, records):
                try:
                    source_text(row)
                except ExtractionInputError:
                    continue
                if (record["state"] == "draft" and not record["locked"] and record["assignment"]
                        and record["assignment"]["origin"].startswith("automatic_")
                        and record["assignment"] == record["proposal"]):
                    expected = record["revision"]
                    record["state"] = "confirmed"
                    record["source_fingerprint"] = chunk_fingerprint(row)
                    if record["assignment"].get("profile"):
                        ref = record["assignment"]["profile"]
                        key = (ref["profile_id"], ref["version"])
                        if key not in seen_profiles:
                            seen_profiles.add(key)
                            required.append(ref)
                    updates.append((expected, record, False))
            if updates:
                await self.assert_source(session, rows)
                await self.call("save", review_id, updates, require_profiles=required)
                confirmed += len(updates)
        return {"review_id": review_id, "confirmed": confirmed, "total": len(ids)}

    async def final(self, review_id, chunk_id):
        session, rows, records = await self.load(review_id, [chunk_id])
        await self.scope(session)
        record = records[0]
        if record["state"] not in ("confirmed", "skipped"):
            raise ReviewConflict("Chunk must be confirmed or skipped before extraction")
        await self.call("validate_record_profile",review_id,chunk_id,record["revision"])
        # Profile revisions are immutable. A newer profile does not rewrite a confirmed snapshot.
        return {"review_id": review_id, "document_id": session["document_id"],
                "source_revision": session["source_revision"], "chunk": rows[0],
                "review": record}
