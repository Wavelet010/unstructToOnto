"""Profile revisions in the existing M2 SQLite registry, with atomic scope checks."""
import hashlib
import json
from .ontology_registry import OntologyNotFound, validate_id
from .profile_models import ProfileConfig
from .profile_validation import InvalidProfile, validate_profile, selected_schema


class ProfileNotFound(LookupError):
    pass


class ProfileConflict(RuntimeError):
    pass


class ProfileRegistry:
    def __init__(self, ontologies):
        self.ontologies = ontologies
        with ontologies._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS profile_versions (
                    profile_id TEXT NOT NULL, version TEXT NOT NULL, config_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    PRIMARY KEY(profile_id, version)
                );
                CREATE TABLE IF NOT EXISTS profile_active (
                    profile_id TEXT PRIMARY KEY, version TEXT NOT NULL,
                    FOREIGN KEY(profile_id, version) REFERENCES profile_versions(profile_id, version)
                );
            """)

    def _schemas(self, db, config, require_active=False):
        schemas = {}
        for sel in config.ontologies:
            try:
                view = self.ontologies._view(self.ontologies._record(db, sel.ontology_id, sel.version))
                if require_active:
                    active = db.execute("SELECT version FROM ontology_active WHERE ontology_id=?", (sel.ontology_id,)).fetchone()
                    if active is None or active["version"] != sel.version:
                        raise ProfileConflict(f"Ontology {sel.ontology_id} version is no longer active")
            except OntologyNotFound as exc:
                raise ProfileConflict(f"Ontology {sel.ontology_id} revision is absent or inactive") from exc
            schemas[sel.ontology_id] = view
        return schemas

    def _record(self, db, profile_id, version=None):
        if version is None:
            row = db.execute("""SELECT v.* FROM profile_versions v JOIN profile_active a
                USING(profile_id,version) WHERE v.profile_id=?""", (profile_id,)).fetchone()
        else:
            row = db.execute("SELECT * FROM profile_versions WHERE profile_id=? AND version=?",
                             (profile_id, version)).fetchone()
        if row is None:
            raise ProfileNotFound(profile_id)
        return row

    def _view(self, db, row):
        config = ProfileConfig.model_validate_json(row["config_json"])
        active = db.execute("SELECT version FROM profile_active WHERE profile_id=?", (row["profile_id"],)).fetchone()
        is_active = active is not None and active["version"] == row["version"]
        scope_current = all(
            (current := db.execute("SELECT version FROM ontology_active WHERE ontology_id=?",
                                  (sel.ontology_id,)).fetchone()) is not None
            and current["version"] == sel.version for sel in config.ontologies
        )
        return {"profile_id": row["profile_id"], "version": row["version"],
                "created_at": row["created_at"], "active": is_active,
                "scope_current": scope_current, "eligible": is_active and scope_current,
                "config": config.model_dump(mode="json")}

    def put(self, profile_id, config, expected_version=None, create_only=False):
        validate_id(profile_id)
        data = json.dumps(config.model_dump(mode="json"), ensure_ascii=False,
                          sort_keys=True, separators=(",", ":"), allow_nan=False)
        if len(data.encode("utf-8")) > 8 * 1024 * 1024:
            raise InvalidProfile("Profile exceeds 8 MiB")
        version = hashlib.sha256(data.encode("utf-8")).hexdigest()
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT version FROM profile_active WHERE profile_id=?", (profile_id,)).fetchone()
            current = row["version"] if row else None
            if create_only and db.execute("SELECT 1 FROM profile_versions WHERE profile_id=? LIMIT 1", (profile_id,)).fetchone():
                raise ProfileConflict("Target profile ID already exists")
            if current != version and current != expected_version:
                raise ProfileConflict("Active profile changed; supply current expected_version")
            schemas = self._schemas(db, config, require_active=True)
            validate_profile(config, schemas)
            db.execute("INSERT OR IGNORE INTO profile_versions(profile_id,version,config_json) VALUES (?,?,?)",
                       (profile_id, version, data))
            db.execute("INSERT INTO profile_active VALUES (?,?) ON CONFLICT(profile_id) DO UPDATE SET version=excluded.version",
                       (profile_id, version))
            return self._view(db, self._record(db, profile_id, version))

    def get(self, profile_id, version=None):
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            return self._view(db, self._record(db, profile_id, version))

    def list(self):
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            rows = db.execute("""SELECT v.* FROM profile_versions v JOIN profile_active a
                                 USING(profile_id,version) ORDER BY profile_id""").fetchall()
            return [self._view(db, row) for row in rows]

    def versions(self, profile_id):
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            rows = db.execute("SELECT * FROM profile_versions WHERE profile_id=? ORDER BY created_at DESC,version",
                              (profile_id,)).fetchall()
            if not rows:
                raise ProfileNotFound(profile_id)
            return [self._view(db, row) for row in rows]

    def deactivate(self, profile_id, expected_version):
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._record(db, profile_id)
            if row["version"] != expected_version:
                raise ProfileConflict("Active profile changed")
            db.execute("DELETE FROM profile_active WHERE profile_id=?", (profile_id,))

    def copy(self, profile_id, target_id, name=None, version=None):
        if target_id == profile_id:
            raise ProfileConflict("Copy must use a different profile ID")
        source = self.get(profile_id, version)
        config = ProfileConfig.model_validate(source["config"])
        if name is not None:
            config = config.model_copy(update={"name": name})
        return self.put(target_id, config, create_only=True)

    def validate_draft(self, config):
        data = config.model_dump_json().encode("utf-8")
        if len(data) > 8 * 1024 * 1024:
            raise InvalidProfile("Profile exceeds 8 MiB")
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            schemas = self._schemas(db, config, require_active=True)
            validate_profile(config, schemas)
            return config.model_dump(mode="json")

    def migrate_draft(self, config):
        """Rebind stale ontology selections in a profile draft to active versions without saving."""
        from .profile_models import OntologySelection
        from .profile_validation import project_selections, validate_selection, validate_examples
        dumped = config.model_dump(mode="json")
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            active_schemas = {}
            for sel in dumped["ontologies"]:
                oid = sel["ontology_id"]
                if oid in active_schemas:
                    continue
                row = db.execute("SELECT version FROM ontology_active WHERE ontology_id=?", (oid,)).fetchone()
                if row is not None:
                    active_schemas[oid] = self.ontologies._view(self.ontologies._record(db, oid, row["version"]))
            kept, report = project_selections(dumped["ontologies"], active_schemas)
            invalid_examples = []
            if kept:
                parsed_selections = [OntologySelection.model_validate(s) for s in kept]
                scopes = validate_selection(parsed_selections, active_schemas)
                for ex in config.examples:
                    try:
                        validate_examples([ex], scopes)
                    except InvalidProfile as exc:
                        invalid_examples.append({"id": ex.id, "reason": str(exc)})
            else:
                for ex in config.examples:
                    invalid_examples.append({"id": ex.id, "reason": "No retained ontology classes after migration"})
            report["invalid_examples"] = invalid_examples
            migrated = {**dumped, "ontologies": kept}
            return {"config": migrated, "report": report}

    def preview(self, profile_id, version=None):
        """Resolve frozen definitions for prompt construction; no model call."""
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            row = self._record(db, profile_id, version)
            config = ProfileConfig.model_validate_json(row["config_json"])
            schemas = self._schemas(db, config)
            return {**self._view(db, row), "selected_schema": selected_schema(config, schemas)}

    def eligible_snapshot(self, ontology_ids):
        """One read snapshot for authorized ontology revisions and profiles."""
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            return self._eligible_snapshot(db, ontology_ids)

    def _eligible_snapshot(self, db, ontology_ids):
        schemas = self.ontologies._active_snapshot(db, ontology_ids)
        authorized = {s["ontology_id"]: s["version"] for s in schemas}
        rows = db.execute("""SELECT v.* FROM profile_versions v JOIN profile_active a
                            USING(profile_id,version) ORDER BY profile_id""").fetchall()
        profiles = []
        for row in rows:
            config = ProfileConfig.model_validate_json(row["config_json"])
            if all(authorized.get(s.ontology_id) == s.version for s in config.ontologies):
                profiles.append(self._view(db, row))
        return schemas, profiles
