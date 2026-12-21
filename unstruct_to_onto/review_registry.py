"""Persist review sessions and independently revisioned chunk decisions in M2 SQLite."""
import hashlib
import json
import uuid
from copy import deepcopy


class ReviewNotFound(LookupError):
    pass


class ReviewConflict(RuntimeError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def refs(profiles):
    return [{"profile_id": p["profile_id"], "version": p["version"]} for p in profiles]


def blank(chunk_id):
    return {"chunk_id": chunk_id, "revision": 0, "state": "pending", "locked": False,
            "source_fingerprint": None, "candidates": None, "proposal": None,
            "assignment": None, "decision_generation": 0}


class ReviewRegistry:
    def __init__(self, profiles):
        self.profiles = profiles
        self.ontologies = profiles.ontologies
        with self.ontologies._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS review_sessions (
                    review_id TEXT PRIMARY KEY, document_id TEXT NOT NULL,
                    session_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE INDEX IF NOT EXISTS review_document_idx ON review_sessions(document_id);
                CREATE TABLE IF NOT EXISTS review_chunks (
                    review_id TEXT NOT NULL, chunk_id TEXT NOT NULL, revision INTEGER NOT NULL,
                    record_json TEXT NOT NULL,
                    PRIMARY KEY(review_id, chunk_id),
                    FOREIGN KEY(review_id) REFERENCES review_sessions(review_id)
                );
                CREATE TABLE IF NOT EXISTS review_chunk_derivations (
                    review_id TEXT NOT NULL, chunk_id TEXT NOT NULL, recipe_json TEXT NOT NULL,
                    PRIMARY KEY(review_id,chunk_id),
                    FOREIGN KEY(review_id) REFERENCES review_sessions(review_id)
                );
                CREATE TABLE IF NOT EXISTS review_layout_edits (
                    review_id TEXT NOT NULL, layout_revision INTEGER NOT NULL, edit_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    PRIMARY KEY(review_id,layout_revision),
                    FOREIGN KEY(review_id) REFERENCES review_sessions(review_id)
                );
            """)
            # Remove historical UI-only locks without changing revision or
            # decision generation. Actual running-attempt fences still apply.
            db.execute("""UPDATE review_chunks
                SET record_json=json_set(record_json,'$.locked',json('false'))
                WHERE json_extract(record_json,'$.locked')=1""")

    def _session(self, db, review_id):
        row = db.execute("SELECT * FROM review_sessions WHERE review_id=?", (review_id,)).fetchone()
        if row is None:
            raise ReviewNotFound(review_id)
        return {**json.loads(row["session_json"]), "created_at": row["created_at"]}

    def recipes(self, review_id, ids):
        with self.ontologies._connect() as db:
            result={}
            for cid in ids:
                row=db.execute("SELECT recipe_json FROM review_chunk_derivations WHERE review_id=? AND chunk_id=?",
                               (review_id,cid)).fetchone()
                if row:
                    result[cid]=json.loads(row["recipe_json"])
            return result

    def layout_history(self, review_id, offset=0, limit=50):
        with self.ontologies._connect() as db:
            self._session(db,review_id)
            rows=db.execute("""SELECT layout_revision,edit_json,created_at FROM review_layout_edits
                WHERE review_id=? ORDER BY layout_revision DESC LIMIT ? OFFSET ?""",
                (review_id,limit,offset)).fetchall()
            return [{**json.loads(r["edit_json"]),"layout_revision":r["layout_revision"],
                     "created_at":r["created_at"]} for r in rows]

    def replace_layout(self, review_id, expected_layout, expected_records, recipes, preview_hash, *, insert_index=None, strategy=None):
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            session=self._session(db,review_id)
            self._current_scope(db,session)
            if session.get("layout_revision",0)!=expected_layout:
                raise ReviewConflict("Chunk layout changed; reload")
            ids=[r["chunk_id"] for r in expected_records]
            if ids:
                try:
                    start=session["chunk_ids"].index(ids[0])
                except ValueError as exc:
                    raise ReviewConflict("Selected chunk was replaced; reload") from exc
            else:
                start=len(session["chunk_ids"]) if insert_index is None else insert_index
                if not 0<=start<=len(session["chunk_ids"]):
                    raise ReviewConflict("Invalid insertion index")
            if session["chunk_ids"][start:start+len(ids)]!=ids:
                raise ReviewConflict("Select adjacent chunks in document order")
            self._assert_idle(db,review_id)
            if len(session["chunk_ids"])-len(ids)+len(recipes)<1:
                raise ReviewConflict("Keep at least one chunk; add a new chunk first")
            for record in expected_records:
                old=self._record(db,session,record["chunk_id"])
                if old["revision"]!=record["revision"]:
                    raise ReviewConflict("Selected decision changed")
            session.setdefault("native_chunk_ids",list(session["chunk_ids"]))
            new_ids=[]
            replacement_ids=[]
            retained_ids=[]
            for retained,recipe in recipes:
                if retained is not None:
                    if retained not in ids or retained in retained_ids:
                        raise ReviewConflict("Invalid retained chunk")
                    retained_ids.append(retained)
                    replacement_ids.append(retained)
                    continue
                cid="manual-"+uuid.uuid4().hex
                db.execute("INSERT INTO review_chunk_derivations VALUES (?,?,?)",
                           (review_id,cid,canonical(recipe)))
                new_ids.append(cid)
                replacement_ids.append(cid)
            session["chunk_ids"][start:start+len(ids)]=replacement_ids
            session["layout_revision"]=expected_layout+1
            if strategy is not None:
                session["chunk_strategy"]=strategy
            edit={"retired_chunk_ids":[cid for cid in ids if cid not in retained_ids],
                  "new_chunk_ids":new_ids,"retained_chunk_ids":retained_ids,
                  "replacement_chunk_ids":replacement_ids,"preview_hash":preview_hash,
                  "retired_revisions":[{"chunk_id":r["chunk_id"],"revision":r["revision"]} for r in expected_records if r["chunk_id"] not in retained_ids]}
            db.execute("INSERT INTO review_layout_edits(review_id,layout_revision,edit_json) VALUES (?,?,?)",
                       (review_id,session["layout_revision"],canonical(edit)))
            db.execute("UPDATE review_sessions SET session_json=? WHERE review_id=?",
                       (canonical({k:v for k,v in session.items() if k!="created_at"}),review_id))
            return {**edit,"layout_revision":session["layout_revision"],"total":len(session["chunk_ids"]),
                    "offset":start}

    def _assert_idle(self,db,review_id):
        # SQLite transaction fences both job creation and attempt reservation.
        for table,states in (("review_jobs",("queued","running","cancel_requested")),
                             ("extraction_attempts",("running",))):
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
                marks=",".join("?" for _ in states)
                if db.execute(f"SELECT 1 FROM {table} WHERE review_id=? AND state IN ({marks}) LIMIT 1",
                              (review_id,*states)).fetchone():
                    raise ReviewConflict("Finish/cancel the active job or extraction before editing chunks")

    def update_strategy(self,review_id,request):
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            session=self._session(db,review_id)
            self._current_scope(db,session)
            self._assert_idle(db,review_id)
            if (session.get("layout_revision",0)!=request.expected_layout_revision or
                    session.get("strategy_revision",0)!=request.expected_strategy_revision):
                raise ReviewConflict("Layout or strategy changed; reload")
            config={**session["config"],**request.model_dump(mode="json",exclude={"expected_layout_revision","expected_strategy_revision"})}
            if config.get("fixed_profile"):
                self._active_profile(db, session, config["fixed_profile"])
            if config==session["config"]:
                return session
            for cid in session["chunk_ids"]:
                old=self._record(db,session,cid)
                rec=blank(cid)
                rec.update(revision=old["revision"]+1,decision_generation=old.get("decision_generation",0)+1,
                           source_fingerprint=old["source_fingerprint"])
                db.execute("""INSERT INTO review_chunks(review_id,chunk_id,revision,record_json) VALUES (?,?,?,?)
                    ON CONFLICT(review_id,chunk_id) DO UPDATE SET revision=excluded.revision,record_json=excluded.record_json""",
                    (review_id,cid,rec["revision"],canonical(rec)))
            session["config"]=config
            session["strategy_revision"]=session.get("strategy_revision",0)+1
            db.execute("UPDATE review_sessions SET session_json=? WHERE review_id=?",
                       (canonical({k:v for k,v in session.items() if k!="created_at"}),review_id))
            return session

    def _current_scope(self, db, session):
        for s in session["scope"]:
            stored = db.execute("SELECT 1 FROM ontology_versions WHERE ontology_id=? AND version=?",
                                (s["ontology_id"], s["version"])).fetchone()
            if stored is None:
                raise ReviewConflict("Frozen ontology version is missing")

    def frozen_scope(self, session, include_profiles=False):
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            self._current_scope(db, session)
            schemas = [self.ontologies._view(self.ontologies._record(db, s["ontology_id"], s["version"]))
                       for s in session["scope"]]
            return schemas, self._scope_profiles(db, session) if include_profiles else []

    def _scope_profiles(self, db, session):
        allowed = {s["ontology_id"]: s["version"] for s in session["scope"]}
        rows = db.execute("""SELECT v.* FROM profile_versions v JOIN profile_active a
                             USING(profile_id,version) ORDER BY profile_id""").fetchall()
        profiles = []
        for row in rows:
            profile = self.profiles._view(db, row)
            if all(allowed.get(s["ontology_id"]) == s["version"] for s in profile["config"]["ontologies"]):
                profiles.append({**profile, "eligible": True})
        return profiles

    def _active_profile(self, db, session, ref):
        row = db.execute("SELECT version FROM profile_active WHERE profile_id=?", (ref["profile_id"],)).fetchone()
        historical = any(
            (current := db.execute("SELECT version FROM ontology_active WHERE ontology_id=?",
                                  (s["ontology_id"],)).fetchone()) is None or
            current["version"] != s["version"] for s in session["scope"])
        if (row is None or row["version"] != ref["version"]) and not historical:
            raise ReviewConflict("Profile revision is no longer active")
        profile = self.profiles._view(db, self.profiles._record(db, ref["profile_id"], ref["version"]))
        allowed = {s["ontology_id"]: s["version"] for s in session["scope"]}
        if any(allowed.get(s["ontology_id"]) != s["version"]
                                           for s in profile["config"]["ontologies"]):
            raise ReviewConflict("Profile is outside review scope")
        return profile

    def _create(self, db, document_id, source, chunk_ids, schemas, config):
        scope = [{"ontology_id": s["ontology_id"], "version": s["version"]} for s in schemas]
        session = {"review_id": uuid.uuid4().hex, "document_id": document_id,
                   "source_revision": source, "chunk_ids": list(chunk_ids),
                   "scope": scope, "config": config}
        self._current_scope(db, session)
        if config["fixed_profile"]:
            self._active_profile(db, session, config["fixed_profile"])
        db.execute("INSERT INTO review_sessions(review_id,document_id,session_json) VALUES (?,?,?)",
                   (session["review_id"], document_id, canonical(session)))
        return self._session(db, session["review_id"])

    def create(self, document_id, source, chunk_ids, schemas, config):
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._create(db, document_id, source, chunk_ids, schemas, config)

    def create_with_clone(self, document_id, source, chunk_ids, schemas, config, clone_from_review_id, build_assignment):
        """Create a review cloning manual chunk layout, skipped blocks, and compatible selections as draft."""
        from .profile_validation import project_selections
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            old_session = self._session(db, clone_from_review_id)
            if old_session["document_id"] != document_id:
                raise ReviewConflict("Source review belongs to a different document")
            old_native = list(old_session.get("native_chunk_ids", old_session["chunk_ids"]))
            if old_session["source_revision"] != source or old_native != list(chunk_ids):
                raise ReviewConflict("Document source changed since source review; cannot clone layout")
            effective_ids = list(old_session["chunk_ids"])
            session = self._create(db, document_id, source, effective_ids, schemas, config)
            rid = session["review_id"]
            if old_session.get("layout_revision", 0) > 0 or effective_ids != old_native:
                session["native_chunk_ids"] = old_native
                session["layout_revision"] = old_session.get("layout_revision", 0)
                db.execute("UPDATE review_sessions SET session_json=? WHERE review_id=?",
                           (canonical({k: v for k, v in session.items() if k != "created_at"}), rid))
                for drow in db.execute(
                    "SELECT chunk_id, recipe_json FROM review_chunk_derivations WHERE review_id=?",
                    (clone_from_review_id,),
                ).fetchall():
                    db.execute("INSERT INTO review_chunk_derivations VALUES (?,?,?)",
                               (rid, drow["chunk_id"], drow["recipe_json"]))
            mapped_schemas = {s["ontology_id"]: s for s in schemas}
            skipped_cloned = 0
            draft_cloned = 0
            reset_to_pending = 0
            for cid in effective_ids:
                old_rec = self._record(db, old_session, cid)
                if config["mode"] in ("full","subset","profile_default"):
                    reset_to_pending += 1
                    continue  # New workflow inherits layout only, not prior decisions.
                if old_rec["state"] == "skipped":
                    rec = blank(cid)
                    rec.update(state="skipped", source_fingerprint=old_rec.get("source_fingerprint"),
                               revision=1, decision_generation=1)
                    db.execute("INSERT INTO review_chunks(review_id,chunk_id,revision,record_json) VALUES (?,?,?,?)",
                               (rid, cid, 1, canonical(rec)))
                    skipped_cloned += 1
                    continue
                old_assignment = old_rec.get("assignment")
                if old_assignment and old_assignment.get("selections"):
                    kept, _ = project_selections(old_assignment["selections"], mapped_schemas)
                    if kept:
                        frozen = build_assignment(kept, mapped_schemas)
                        rec = blank(cid)
                        rec.update(state="draft", assignment=frozen,
                                   source_fingerprint=old_rec.get("source_fingerprint"),
                                   revision=1, decision_generation=1)
                        db.execute("INSERT INTO review_chunks(review_id,chunk_id,revision,record_json) VALUES (?,?,?,?)",
                                   (rid, cid, 1, canonical(rec)))
                        draft_cloned += 1
                        continue
                reset_to_pending += 1
            return {
                **self._session(db, rid),
                "clone_summary": {
                    "source_review_id": clone_from_review_id,
                    "layout_cloned": effective_ids != old_native,
                    "skipped_cloned": skipped_cloned,
                    "draft_cloned": draft_cloned,
                    "reset_to_pending": reset_to_pending,
                },
            }

    def get(self, review_id):
        with self.ontologies._connect() as db:
            return self._session(db, review_id)

    def list(self, document_id):
        with self.ontologies._connect() as db:
            rows = db.execute("SELECT * FROM review_sessions WHERE document_id=? ORDER BY created_at DESC,review_id",
                              (document_id,)).fetchall()
            return [{**json.loads(r["session_json"]), "created_at": r["created_at"]} for r in rows]

    def document_ids(self):
        """All documents with persisted review data, including unfinished ones."""
        with self.ontologies._connect() as db:
            return [r[0] for r in db.execute("SELECT DISTINCT document_id FROM review_sessions")]

    def delete_document_data(self, document_id, *, graph_only=False, track_id=None):
        """Delete persisted facts, or cascade all document-owned data after native deletion.

        Preserve shared ontology/profile definitions and identity rules. In-flight
        workers cannot recreate removed records: their writes require existing
        review/attempt/job IDs. Graph-only deletion refuses active work.
        """
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            ids = [r[0] for r in db.execute("SELECT review_id FROM review_sessions WHERE document_id=?", (document_id,))]
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if graph_only:
                for rid in ids:
                    self._assert_idle(db,rid)
            if not graph_only and "ontology_uploads" in tables:
                db.execute("DELETE FROM ontology_uploads WHERE document_id=? OR track_id=?", (document_id,track_id))
            children = ("extraction_attempts",) if graph_only else ("extraction_attempts", "review_jobs", "review_layout_edits", "review_chunk_derivations", "review_chunks")
            for table in children:
                if table in tables:
                    db.execute(f"DELETE FROM {table} WHERE review_id IN (SELECT review_id FROM review_sessions WHERE document_id=?)", (document_id,))
            if not graph_only:
                db.execute("DELETE FROM review_sessions WHERE document_id=?", (document_id,))
            return {"document_id":document_id,"reviews":len(ids),"graph_only":graph_only}

    def _record(self, db, session, chunk_id):
        if chunk_id not in session["chunk_ids"]:
            raise ReviewNotFound(chunk_id)
        row = db.execute("SELECT record_json FROM review_chunks WHERE review_id=? AND chunk_id=?",
                         (session["review_id"], chunk_id)).fetchone()
        record = json.loads(row["record_json"]) if row else blank(chunk_id)
        # Retired persistent user locks never block historical records.
        record["locked"] = False
        return record

    def records(self, review_id, chunk_ids, *, expected_layout=None):
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            session = self._session(db, review_id)
            if expected_layout is not None and session.get("layout_revision",0)!=expected_layout:
                raise ReviewConflict("Chunk layout changed during read; reload")
            return [self._record(db, session, cid) for cid in chunk_ids]

    def _validate_record_profile(self, db, record, cache=None):
        # Pre-audit assignments could bypass strict bounds. Preserve history
        # and allow reset, but never publish or reuse such facts.
        assignment = record.get("assignment")
        if not assignment or not assignment.get("profile"):
            return
        from .profile_models import ProfileConfig, OntologySelection
        from .profile_registry import ProfileNotFound
        from .profile_validation import InvalidProfile
        from .review_scope import validate_profile_bounds
        ref = assignment["profile"]
        key = (ref["profile_id"],ref["version"])
        cache = {} if cache is None else cache
        try:
            if key not in cache:
                row = self.profiles._record(db,*key)
                cache[key] = ProfileConfig.model_validate_json(row["config_json"])
            cfg = cache[key]
            validate_profile_bounds([OntologySelection.model_validate(s) for s in assignment["selections"]],cfg)
        except (InvalidProfile,ProfileNotFound) as exc:
            raise ReviewConflict("Frozen profile scope is invalid; reset or narrow the assignment") from exc

    def validate_record_profile(self, review_id, chunk_id, expected_revision):
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            session = self._session(db,review_id)
            record = self._record(db,session,chunk_id)
            if record["revision"] != expected_revision:
                raise ReviewConflict("Review changed; reload")
            self._validate_record_profile(db,record)

    def get_profile(self, review_id, ref):
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            session = self._session(db, review_id)
            self._current_scope(db, session)
            return self._active_profile(db, session, ref)

    def save(self, review_id, updates, *, expected_profiles=None, require_profiles=(), require_idle=False):
        """Atomic optimistic write; all rows succeed or none do. Never replace a locked row."""
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            session = self._session(db, review_id)
            self._current_scope(db, session)
            if require_idle:
                self._assert_idle(db,review_id)
            if expected_profiles is not None:
                # Reuse M3 eligibility in the same transaction: detect additions,
                # updates and deactivations between vector search and commit.
                active = self._scope_profiles(db, session)
                if refs(active) != expected_profiles:
                    raise ReviewConflict("Eligible profiles changed during matching; retry")
            for ref in require_profiles:
                self._active_profile(db, session, ref)
            seen = set()
            saved = []
            profile_cache = {}
            for expected, record, unlock in updates:
                cid = record["chunk_id"]
                if cid in seen:
                    raise ReviewConflict("Duplicate chunk in batch")
                seen.add(cid)
                old = self._record(db, session, cid)
                if old["revision"] != expected:
                    raise ReviewConflict(f"Chunk {cid} changed; reload")
                record = deepcopy(record)
                record["locked"] = False
                if not unlock:
                    self._validate_record_profile(db,record,profile_cache)
                # Lock/unlock alone does not change facts. Once a decision or
                # source changes, returning to it must not revive old facts.
                changed = any(old.get(k)!=record.get(k) for k in
                              ("state","assignment","source_fingerprint","candidates"))
                record["decision_generation"] = old.get("decision_generation",0)+int(changed)
                record["revision"] = expected + 1
                db.execute("""INSERT INTO review_chunks(review_id,chunk_id,revision,record_json)
                    VALUES (?,?,?,?) ON CONFLICT(review_id,chunk_id) DO UPDATE
                    SET revision=excluded.revision,record_json=excluded.record_json""",
                    (review_id, cid, record["revision"], canonical(record)))
                saved.append(record)
            return saved
