"""Bridge LightRAG EmbeddingFunc to the original TrustGraph selection primitives."""
import asyncio
import json
from collections import OrderedDict, defaultdict
import numpy as np
from .ontology_schema import restore_parsed_ontology
from .trustgraph_core.parser import OntologyState
from .trustgraph_core.service_core import ServiceCore


class IndexUnavailable(RuntimeError):
    pass


class IncompatibleScope(ValueError):
    pass


class EmbeddingAdapter:
    def __init__(self, embedding_func):
        self.func = embedding_func

    async def vectors(self, texts, context):
        if self.func is None:
            raise IndexUnavailable("Configure LightRAG embedding model first")
        try:
            result = np.asarray(await self.func(texts, context=context), dtype=np.float32)
            expected = (len(texts), self.func.embedding_dim)
            if result.shape != expected or not np.isfinite(result).all():
                raise ValueError("Invalid embedding shape or nonfinite values")
            norms = np.linalg.norm(result, axis=1)
            if not np.isfinite(norms).all() or np.any(norms == 0):
                raise ValueError("Invalid embedding norm")
            return result
        except Exception as exc:
            raise IndexUnavailable("LightRAG embedding call failed or returned invalid vectors") from exc

    async def embed(self, texts):
        # This is the client contract consumed by the original TG batch indexer.
        return await self.vectors(texts, "document")


class OntologyIndex(ServiceCore):
    def __init__(self, embedding_func, cache_size=4):
        self.embedding = EmbeddingAdapter(embedding_func)
        self.cache = OrderedDict()
        self.lock = asyncio.Lock()
        self.cache_size = cache_size

    def _active_flows(self):
        # Only adapts the upstream embedding transport; no actual message queue.
        return [lambda name: self.embedding]

    async def _index(self, snapshot):
        key = tuple((schema["ontology_id"], schema["version"]) for schema in snapshot)
        async with self.lock:
            if key in self.cache:
                self.cache.move_to_end(key)
                return self.cache[key]
            for schema in snapshot:
                if not schema["matchable"]:
                    raise IncompatibleScope(f"{schema['ontology_id']} has unsupported ontology axioms")
            if self.embedding.func is None:
                raise IndexUnavailable("Configure LightRAG embedding model first")
            try:
                from .trustgraph_core.vector_store import InMemoryVectorStore
            except ImportError as exc:
                raise IndexUnavailable("Install ontology requirements including faiss-cpu") from exc
            states = {}
            schemas = {}
            for schema in snapshot:
                parsed = restore_parsed_ontology(schema)
                schemas[schema["ontology_id"]] = schema
                states[schema["ontology_id"]] = OntologyState(parsed, state="loading")
            store = InMemoryVectorStore(dimension=self.embedding.func.embedding_dim, index_type="flat")
            for state in states.values():
                count = await self._embed_ontology("", state, store)
                if count != state.ontology.total_elements:
                    # Upstream logs and swallows failed batches. Do not publish a partial index.
                    raise IndexUnavailable("Incomplete ontology embedding; retry after checking model")
                state.state = "ready"
            data = (store, states, schemas)
            self.cache[key] = data
            while len(self.cache) > self.cache_size:
                self.cache.popitem(last=False)
            return data

    async def match(self, snapshot, text, top_k=20, threshold=0.3, *, query=None, indexed=None):
        if not snapshot:
            raise IncompatibleScope("Select at least one active ontology")
        if not text.strip():
            raise IncompatibleScope("Chunk text is empty")
        if not 1 <= top_k <= 200 or not -1 <= threshold <= 1:
            raise IncompatibleScope("Invalid top_k or threshold")
        store, states, schemas = indexed if indexed is not None else await self._index(snapshot)
        if query is None:
            query = (await self.embedding.vectors([text], "query"))[0]
        # Use original normalized FAISS cosine search; preserve scores below
        # the user threshold as well, including negative scores.
        results = store.search(query, top_k=top_k, threshold=-1.0001)
        candidates = []
        selected = defaultdict(lambda: ({}, {}, {}))
        slots = {"class": 0, "objectProperty": 1, "datatypeProperty": 2}
        groups = ("classes", "object_properties", "datatype_properties")
        for rank, result in enumerate(results, start=1):
            meta = result.metadata
            oid, kind, eid = meta["ontology"], meta["type"], meta["element"]
            slot = slots[kind]
            group = groups[slot]
            element = getattr(states[oid].ontology, group)[eid]
            passed = result.score >= threshold
            candidates.append({
                "rank": rank, "ontology_id": oid, "ontology_version": schemas[oid]["version"],
                "element_id": eid, "element_type": kind, "uri": element.uri,
                "score": result.score, "above_threshold": passed,
                "embedding_text": self._element_text(eid, element),
                "definition": schemas[oid][group][eid],
            })
            if passed:
                selected[oid][slot][eid] = json.dumps(meta["definition"])
        subsets = []
        for oid in sorted(selected):
            classes, obj, dt = selected[oid]
            direct = [set(classes), set(obj), set(dt)]
            # Original TG dependency expansion, scoped to each ontology rather
            # than flattening local names across multiple ontology files.
            self._resolve_dependencies(oid, classes, obj, dt, states)
            subset = {"ontology_id": oid, "version": schemas[oid]["version"],
                      "namespace": states[oid].ontology.namespace}
            # Preserve original full URI metadata, not only the reduced TG fields.
            for group, entries, hits in zip(groups, (classes, obj, dt), direct):
                subset[group] = {eid: {**schemas[oid][group][eid],
                                      "selection_reason": "vector" if eid in hits else "dependency"}
                                 for eid in sorted(entries)}
            subsets.append(subset)
        return {
            "scope": [{"ontology_id": s["ontology_id"], "version": s["version"]} for s in snapshot],
            "similarity_metric": "cosine", "top_k": top_k, "threshold": threshold,
            "candidates": candidates, "subsets": subsets,
            "selection_status": "selected" if subsets else "no_match",
        }
