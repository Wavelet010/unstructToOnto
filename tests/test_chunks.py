import asyncio
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from unstruct_to_onto.chunks import DocumentNotFound, DocumentNotReady, list_prepared_chunks
from unstruct_to_onto.routes import create_ontology_routes


@pytest.fixture
def rag():
    status = {"status": "processed", "metadata": {"skip_kg": True},
              "chunks_list": ["c1", "c2"], "chunks_count": 2,
              "file_path": "report.docx", "updated_at": "v1", "content_hash": "hash"}
    records = {"c1": {"full_doc_id": "d1", "content": "设备", "chunk_order_index": 0,
                      "heading": {"heading": "巡检"}, "sidecar": {"block_ids": ["b1"]},
                      "llm_cache_list": ["private"]},
               "c2": {"full_doc_id": "d1", "content": "网关", "chunk_order_index": 1}}
    return SimpleNamespace(doc_status=SimpleNamespace(get_by_id=AsyncMock(return_value=status)),
                           text_chunks=SimpleNamespace(get_by_ids=AsyncMock(
                               side_effect=lambda ids: [records.get(x) for x in ids])),
                           status=status, records=records)


def run(rag, offset=0, limit=100):
    return asyncio.run(list_prepared_chunks(rag, "d1", offset, limit))


def test_preserves_native_fields_and_paginates(rag):
    result = run(rag, limit=1)
    assert result["total"] == 2
    assert result["chunks"][0]["chunk_id"] == "c1"
    assert result["chunks"][0]["heading"] == {"heading": "巡检"}
    assert result["chunks"][0]["sidecar"] == {"block_ids": ["b1"]}
    assert "llm_cache_list" not in result["chunks"][0]
    assert rag.records["c1"]["llm_cache_list"] == ["private"]
    assert run(rag, offset=1)["chunks"][0]["chunk_id"] == "c2"
    assert run(rag, offset=2)["chunks"] == []


@pytest.mark.parametrize("state", ["pending", "processing", "failed"])
def test_rejects_unfinished_documents(rag, state):
    rag.status["status"] = state
    with pytest.raises(DocumentNotReady):
        run(rag)
    rag.text_chunks.get_by_ids.assert_not_awaited()


def test_rejects_open_extraction(rag):
    rag.status["metadata"]["skip_kg"] = False
    with pytest.raises(DocumentNotReady):
        run(rag)


def test_missing_document(rag):
    rag.doc_status.get_by_id.return_value = None
    with pytest.raises(DocumentNotFound):
        run(rag)


@pytest.mark.parametrize("missing", [True, False])
def test_rejects_missing_or_foreign_chunk(rag, missing):
    if missing:
        del rag.records["c2"]
    else:
        rag.records["c2"]["full_doc_id"] = "another"
    with pytest.raises(DocumentNotReady):
        run(rag)


def test_rejects_concurrent_revision(rag):
    changed = deepcopy(rag.status)
    changed["updated_at"] = "v2"
    rag.doc_status.get_by_id.side_effect = [rag.status, changed]
    with pytest.raises(DocumentNotReady):
        run(rag)


def test_authenticated_route(rag):
    def deny():
        raise HTTPException(401)
    app = FastAPI()
    app.include_router(create_ontology_routes(rag, deny))
    client = TestClient(app)
    url = "/ontology/documents/d1/chunks"
    assert client.get(url).status_code == 401
    app.dependency_overrides[deny] = lambda: None
    assert client.get(url, params={"limit": 1}).json()["chunks"][0]["chunk_id"] == "c1"
    assert client.get(url, params={"limit": 0}).status_code == 422
    rag.status["status"] = "processing"
    assert client.get(url).status_code == 409
    rag.doc_status.get_by_id.return_value = None
    assert client.get(url).status_code == 404
