"""Host-runnable SQLite & registry unit tests for P0 usability changes (no Pydantic 2 required)."""
from pathlib import Path
from types import SimpleNamespace
import pytest
from unstruct_to_onto.ontology_registry import OntologyRegistry
from unstruct_to_onto.review_registry import ReviewRegistry, ReviewConflict
from unstruct_to_onto.extraction_registry import ExtractionRegistry
from unstruct_to_onto.job_registry import JobRegistry

TTL = b"""
@prefix ex: <https://example.org/ont#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ex:Asset a owl:Class ; rdfs:label "Asset"@en .
ex:Pump a owl:Class ; rdfs:subClassOf ex:Asset ; rdfs:label "Pump"@en .
ex:Valve a owl:Class ; rdfs:subClassOf ex:Asset ; rdfs:label "Valve"@en .
ex:serialNumber a owl:DatatypeProperty ;
    rdfs:domain ex:Pump ;
    rdfs:domain ex:Valve ;
    rdfs:range xsd:string ;
    rdfs:label "Serial Number"@en .
"""

TTL_V2 = TTL + b'\nex:Pump rdfs:comment "v2" .\n'


def _registries(tmp_path: Path):
    db = tmp_path / "ontology-registry.sqlite3"
    ont = OntologyRegistry(db)
    rev = ReviewRegistry(SimpleNamespace(ontologies=ont))
    ext = ExtractionRegistry(rev)
    jobs = JobRegistry(rev)
    return ont, rev, ext, jobs


def test_allow_partial_extract_and_document_summaries_sqlite(tmp_path):
    ont, rev, ext, jobs = _registries(tmp_path)
    schema = ont.put("devices", TTL)
    session = rev.create(
        "doc-1",
        {"updated_at": "2026-12-06T00:00:00Z", "content_hash": "abc"},
        ["c1", "c2"],
        [schema],
        {"ontology_ids": ["devices"], "mode": "ontology", "fixed_profile": None},
    )
    rid = session["review_id"]
    c1 = rev.records(rid, ["c1"])[0]
    c1["state"] = "confirmed"
    c1["source_fingerprint"] = "fp1"
    c1["assignment"] = {"origin": "manual_custom", "profile": None, "selections": []}
    saved_c1 = rev.save(rid, [(0, c1, False)])[0]
    details = {"execution_key": "exec-1", "result": None, "error": None}

    # Formal default (allow_partial=False) still blocks while c2 is pending.
    with pytest.raises(ReviewConflict):
        ext.begin(rid, [(saved_c1, details)], force=False, allow_partial=False)

    # Partial preview extraction (allow_partial=True) succeeds for confirmed c1.
    reserved = ext.begin(rid, [(saved_c1, details)], force=False, allow_partial=True)
    attempt, execute = reserved[0]
    assert execute is True and attempt["state"] == "running"
    finished = ext.finish(rid, attempt["attempt_id"], "succeeded", result={"entities": [], "relations": []})
    assert finished["state"] == "succeeded"

    # Summaries report accurate progress without throwing on missing docs.
    summaries = ext.document_summaries(["doc-1", "doc-missing"])
    assert summaries["doc-missing"] is None
    s1 = summaries["doc-1"]
    assert s1["review_id"] == rid
    assert s1["total"] == 2 and s1["confirmed"] == 1 and s1["remaining"] == 1
    assert s1["ready"] is False and s1["current_complete"] == 1 and s1["scope_stale"] is False
    assert s1["active_job"] is None

    # Active job appears in summary.
    job = jobs.create(rid, "match")
    s1_job = ext.document_summaries(["doc-1"])["doc-1"]
    assert s1_job["active_job"]["job_id"] == job["job_id"]
    assert s1_job["active_job"]["state"] == "queued"

    # Upgrading ontology marks existing review summary as scope_stale instead of crashing.
    ont.put("devices", TTL_V2, expected_version=schema["version"])
    s1_stale = ext.document_summaries(["doc-1"])["doc-1"]
    assert s1_stale["scope_stale"] is False and s1_stale["historical_scope"] is True


def test_persisted_identity_rules_and_completed_reviews_sqlite(tmp_path):
    ont, rev, ext, _ = _registries(tmp_path)
    schema = ont.put("devices", TTL)
    ver = schema["version"]

    # Identity rules round-trip, overwrite, and clear.
    assert ext.get_identity_rules([("devices", ver)]) == []
    rule = {
        "ontology_id": "devices",
        "version": ver,
        "class_uri": "https://example.org/ont#Pump",
        "key_attributes": ["https://example.org/ont#serialNumber"],
    }
    ext.save_identity_rules("devices", ver, [rule])
    assert ext.get_identity_rules([("devices", ver)]) == [rule]
    ext.save_identity_rules("devices", ver, [])
    assert ext.get_identity_rules([("devices", ver)]) == []

    # Completed reviews lists only ready + 100% extracted/skipped active-scope reviews.
    session = rev.create(
        "doc-complete",
        {"updated_at": "2026-12-06T00:00:00Z", "content_hash": "xyz"},
        ["c1", "c2"],
        [schema],
        {"ontology_ids": ["devices"], "mode": "ontology", "fixed_profile": None},
    )
    rid = session["review_id"]
    assert ext.completed_reviews() == []

    c1, c2 = rev.records(rid, ["c1", "c2"])
    c1.update(state="confirmed", source_fingerprint="fp1", assignment={"origin": "manual_custom", "profile": None, "selections": []})
    c2.update(state="skipped", source_fingerprint="fp2", assignment=None)
    saved_c1, saved_c2 = rev.save(rid, [(0, c1, False), (0, c2, False)])
    assert ext.completed_reviews() == []  # Ready for review, but not extracted yet.

    details = {"execution_key": "exec-1", "result": None, "error": None}
    (a1, _), (a2, _) = ext.begin(rid, [(saved_c1, details), (saved_c2, details)], force=False)
    assert a2["state"] == "skipped"
    assert ext.completed_reviews() == []  # a1 is still running.

    ext.finish(rid, a1["attempt_id"], "succeeded", result={"entities": [], "relations": []})
    done = ext.completed_reviews()
    assert len(done) == 1 and done[0]["review_id"] == rid and done[0]["document_id"] == "doc-complete"

    # Historical frozen review remains usable after activation of a new version.
    ont.put("devices", TTL_V2, expected_version=ver)
    assert ext.completed_reviews()[0]["review_id"] == rid


def test_p2_project_selections_and_review_clone_sqlite(tmp_path):
    from unstruct_to_onto.profile_validation import project_selections

    ont, rev, _, _ = _registries(tmp_path)
    s1 = ont.put("devices", TTL)
    # V2 removes Valve class while keeping Asset, Pump, and serialNumber on Pump.
    ttl_drop_valve = b"""
@prefix ex: <https://example.org/ont#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ex:Asset a owl:Class ; rdfs:label "Asset"@en .
ex:Pump a owl:Class ; rdfs:subClassOf ex:Asset ; rdfs:label "Pump"@en .
ex:serialNumber a owl:DatatypeProperty ;
    rdfs:domain ex:Pump ;
    rdfs:range xsd:string ;
    rdfs:label "Serial Number"@en .
"""
    s2 = ont.put("devices", ttl_drop_valve, expected_version=s1["version"])

    # 1. project_selections retains Pump+serialNumber, drops removed Valve, reports upgrade diff.
    old_sel = [{
        "ontology_id": "devices",
        "version": s1["version"],
        "classes": [
            {"uri": "https://example.org/ont#Pump", "attributes": ["https://example.org/ont#serialNumber"]},
            {"uri": "https://example.org/ont#Valve", "attributes": ["https://example.org/ont#serialNumber"]},
        ],
        "relations": [],
    }]
    kept, report = project_selections(old_sel, {"devices": s2})
    assert len(kept) == 1 and kept[0]["version"] == s2["version"]
    assert kept[0]["classes"] == [{"uri": "https://example.org/ont#Pump", "attributes": ["https://example.org/ont#serialNumber"]}]
    assert len(report["upgraded"]) == 1
    assert [d["uri"] for d in report["dropped_classes"]] == ["https://example.org/ont#Valve"]

    # 2. ReviewRegistry.create_with_clone preserves manual layout, skipped chunks, and compatible selections as draft.
    # Re-create v1 review by putting v1 first on a fresh ontology id.
    s_old = ont.put("plant", TTL)
    src_rev = {"updated_at": "2026-12-06T00:00:00Z", "content_hash": "h1"}
    r1 = rev.create("doc-clone", src_rev, ["c1", "c2"], [s_old], {"ontology_ids": ["plant"], "mode": "ontology", "fixed_profile": None})
    # Simulate a manual chunk split replacing c1 with manual-1a + manual-1b.
    c1_rec = rev.records(r1["review_id"], ["c1"])[0]
    edit = rev.replace_layout(
        r1["review_id"],
        0,
        [c1_rec],
        [
            (None, [{"native_chunk_id": "c1", "start": 0, "end": 5, "native_fingerprint": "fp", "separator": ""}]),
            (None, [{"native_chunk_id": "c1", "start": 5, "end": 10, "native_fingerprint": "fp", "separator": ""}]),
        ],
        "0" * 64,
    )
    m1, m2 = edit["new_chunk_ids"]
    rec_m1, rec_m2, rec_c2 = rev.records(r1["review_id"], [m1, m2, "c2"])
    rec_m1.update(state="confirmed", source_fingerprint="fp-m1", assignment={
        "origin": "manual_custom", "profile": None,
        "selections": [{
            "ontology_id": "plant", "version": s_old["version"],
            "classes": [{"uri": "https://example.org/ont#Pump", "attributes": ["https://example.org/ont#serialNumber"]}],
            "relations": [],
        }],
    })
    rec_m2.update(state="confirmed", source_fingerprint="fp-m2", assignment={
        "origin": "manual_custom", "profile": None,
        "selections": [{
            "ontology_id": "plant", "version": s_old["version"],
            "classes": [{"uri": "https://example.org/ont#Valve", "attributes": []}],
            "relations": [],
        }],
    })
    rec_c2.update(state="skipped", source_fingerprint="fp-c2", assignment=None)
    rev.save(r1["review_id"], [(0, rec_m1, False), (0, rec_m2, False), (0, rec_c2, False)])

    # Upgrade ontology to drop Valve, then clone r1 into r2.
    s_new = ont.put("plant", ttl_drop_valve, expected_version=s_old["version"])
    r2 = rev.create_with_clone(
        "doc-clone", src_rev, ["c1", "c2"], [s_new],
        {"ontology_ids": ["plant"], "mode": "ontology", "fixed_profile": None, "use_heading_context": True},
        r1["review_id"],
        lambda kept_sel, _schemas: {"origin": "manual_custom", "profile": None, "selections": kept_sel},
    )
    assert r2["chunk_ids"] == [m1, m2, "c2"]
    assert r2["clone_summary"]["layout_cloned"] is True
    assert r2["clone_summary"]["draft_cloned"] == 1
    assert r2["clone_summary"]["skipped_cloned"] == 1
    assert r2["clone_summary"]["reset_to_pending"] == 1
    # Derivations were copied to r2.
    assert set(rev.recipes(r2["review_id"], [m1, m2]).keys()) == {m1, m2}
    n_m1, n_m2, n_c2 = rev.records(r2["review_id"], [m1, m2, "c2"])
    assert n_m1["state"] == "draft" and n_m1["assignment"]["selections"][0]["version"] == s_new["version"]
    assert n_m2["state"] == "pending"  # Valve dropped -> reset to pending!
    assert n_c2["state"] == "skipped"
