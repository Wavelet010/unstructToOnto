"""Preset ranking using M2 embeddings and TrustGraph's original FAISS store."""
import asyncio
from collections import OrderedDict, defaultdict
from .ontology_index import IncompatibleScope, IndexUnavailable


class ProfileIndex:
    def __init__(self, ontology_index, cache_size=4):
        self.ontology_index = ontology_index
        self.embedding = ontology_index.embedding
        self.cache = OrderedDict()
        self.lock = asyncio.Lock()
        self.cache_size = cache_size

    @staticmethod
    def _description(config):
        return "\n".join(filter(None, [config["name"], config["description"],
                          config["matching_instruction"], " ".join(config["keywords"])]))

    async def _index(self, profiles):
        key = tuple((p["profile_id"], p["version"]) for p in profiles)
        async with self.lock:
            if key in self.cache:
                self.cache.move_to_end(key)
                return self.cache[key]
            if self.embedding.func is None:
                raise IndexUnavailable("Configure LightRAG embedding model first")
            try:
                from .trustgraph_core.vector_store import InMemoryVectorStore
            except ImportError as exc:
                raise IndexUnavailable("Install ontology requirements including faiss-cpu") from exc
            store = InMemoryVectorStore(dimension=self.embedding.func.embedding_dim, index_type="flat")
            rows = []
            for profile in profiles:
                pid = profile["profile_id"]
                config = profile["config"]
                rows.append((pid + ":description", self._description(config),
                             {"profile_id": pid, "kind": "description"}))
                for example in config["examples"]:
                    # Negative examples are prompt guidance, not positive retrieval signals.
                    if example["kind"] == "positive":
                        rows.append((pid + ":example:" + example["id"], example["text"],
                                     {"profile_id": pid, "kind": "example", "example_id": example["id"]}))
            for start in range(0, len(rows), 50):
                batch = rows[start:start + 50]
                vectors = await self.embedding.vectors([r[1] for r in batch], "document")
                store.add_batch([r[0] for r in batch], vectors, [r[2] for r in batch])
            self.cache[key] = store
            while len(self.cache) > self.cache_size:
                self.cache.popitem(last=False)
            return store

    async def match(self, schemas, profiles, text, top_k=10, threshold=0.3, *, query=None, ontology_store=None):
        if not text.strip():
            raise IncompatibleScope("Matching text is empty")
        if len(profiles) > 128:
            raise IncompatibleScope("More than 128 eligible profiles; narrow the ontology scope")
        result = {"scope": [{"ontology_id": s["ontology_id"], "version": s["version"]} for s in schemas],
                  "top_k": top_k, "threshold": threshold, "eligible_count": len(profiles),
                  "ranking_method": "weighted_cosine_v1", "candidates": [],
                  "selection_status": "no_match"}
        if not profiles:
            return result
        # Only index ontologies actually referenced by eligible profiles. Share
        # OntologyIndex's existing cache and original batch indexing machinery.
        needed = {s["ontology_id"] for p in profiles for s in p["config"]["ontologies"]}
        scoped = [s for s in schemas if s["ontology_id"] in needed]
        if ontology_store is None:
            ontology_store, _, _ = await self.ontology_index._index(scoped)
        profile_store = await self._index(profiles)
        # Joint matching supplies the same query and authorized ontology store.
        if query is None:
            query = (await self.embedding.vectors([text], "query"))[0]
        profile_hits = profile_store.search(query, top_k=profile_store.size(), threshold=-1.0001)
        ontology_hits = ontology_store.search(query, top_k=ontology_store.size(), threshold=-1.0001)
        descriptions = {}
        examples = defaultdict(list)
        for hit in profile_hits:
            meta = hit.metadata
            if meta["kind"] == "description":
                descriptions[meta["profile_id"]] = hit.score
            else:
                examples[meta["profile_id"]].append({"example_id": meta["example_id"], "score": hit.score})
        ontology_scores = {}
        for hit in ontology_hits:
            meta = hit.metadata
            ontology_scores[(meta["ontology"], meta["type"], meta["definition"]["uri"])] = hit.score
        ranked = []
        for p in profiles:
            pid, config = p["profile_id"], p["config"]
            selected = set()
            for sel in config["ontologies"]:
                oid = sel["ontology_id"]
                for cls in sel["classes"]:
                    selected.add((oid, "class", cls["uri"]))
                    selected.update((oid, "datatypeProperty", uri) for uri in cls["attributes"])
                selected.update((oid, "objectProperty", uri) for uri in sel["relations"])
            if any(key not in ontology_scores for key in selected):
                raise IndexUnavailable("Missing ontology score for a selected element")
            # Mean of up to 3 strongest selected elements/examples, avoiding
            # a summed-score advantage for profiles with a larger allowlist.
            best_scope = sorted([(key, ontology_scores[key]) for key in selected],
                                key=lambda v: (-v[1], v[0]))[:3]
            best_examples = sorted(examples[pid], key=lambda v: (-v["score"], v["example_id"]))[:3]
            scope_score = sum(v for _, v in best_scope) / len(best_scope)
            example_score = (sum(v["score"] for v in best_examples) / len(best_examples)
                             if best_examples else None)
            components = {"description": descriptions[pid], "examples": example_score, "ontology": scope_score}
            weights = {"description": 0.4, "examples": 0.4, "ontology": 0.2}
            total = sum(weights[k] for k, v in components.items() if v is not None)
            score = sum(weights[k] * v for k, v in components.items() if v is not None) / total
            ranked.append({"profile_id": pid, "version": p["version"], "name": config["name"],
                           "score": score, "above_threshold": score >= threshold,
                           "components": components, "effective_weights": {
                               k: weights[k] / total if v is not None else 0
                               for k, v in components.items()},
                           "example_hits": best_examples,
                           "ontology_hits": [{"ontology_id": key[0], "element_type": key[1],
                                              "uri": key[2], "score": v} for key, v in best_scope],
                           "exclusion_instruction": config["exclusion_instruction"]})
        ranked.sort(key=lambda v: (-v["score"], v["profile_id"]))
        result["candidates"] = [{"rank": i, **row} for i, row in enumerate(ranked[:top_k], 1)]
        if any(row["above_threshold"] for row in result["candidates"]):
            result["selection_status"] = "candidates_available"
        # A ranking is not a final assignment. M4 handles selection and locks.
        return result
