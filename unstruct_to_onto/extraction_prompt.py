"""Render frozen M4 assignments using the original TrustGraph variable contract."""
import os
from pathlib import Path
from types import SimpleNamespace
from .review_registry import canonical, fingerprint
from .trustgraph_core.extraction_core import ExtractionCore


class ExtractionInputError(ValueError):
    pass


SYSTEM_PATH = Path(__file__).with_name("prompts") / "extraction_system.txt"
CORE = ExtractionCore()


def source_text(chunk):
    # Original LightRAG text_chunks content, not its embedding_text or generated
    # multimodal descriptions. A text chunk may contain parser markup or tables.
    sidecar = chunk.get("sidecar") or {}
    if isinstance(sidecar, dict) and sidecar.get("type") in ("image", "drawing", "table", "equation"):
        raise ExtractionInputError("Generated multimodal chunk is not original text; skip it or use a future modality-aware extractor")
    if not chunk["content"].strip():
        raise ExtractionInputError("Blank source chunk")
    if len(chunk["content"]) > 32000:
        raise ExtractionInputError("Source exceeds 32000 character contract; use a smaller native chunk")
    return chunk["content"]


def example_lines(example):
    entities = {e["id"]: e for e in example["result"]["entities"]}
    lines = []
    for e in entities.values():
        lines.append({"type":"entity", "ontology_id":e["ontology_id"], "id":e["id"],
                      "entity":e["name"], "entity_type":e["class_uri"], "evidence":e["evidence"]})
    for e in entities.values():
        for a in e["attributes"]:
            lines.append({"type":"attribute", "ontology_id":e["ontology_id"], "entity_id":e["id"],
                          "entity":e["name"], "entity_type":e["class_uri"], "attribute":a["uri"],
                          "value":a["value"], "unit":a["unit"], "evidence":a["evidence"]})
    for r in example["result"]["relations"]:
        s, o = entities[r["source"]], entities[r["target"]]
        lines.append({"type":"relationship", "ontology_id":r["ontology_id"],
                      "subject_id":s["id"], "subject":s["name"], "subject_type":s["class_uri"],
                      "relation":r["uri"], "object_id":o["id"], "object":o["name"],
                      "object_type":o["class_uri"], "evidence":r["evidence"]})
    lines.append({"type":"end"})
    return {"example_id":example["id"], "kind":example["kind"], "text":example["text"],
            "expected_jsonl":"\n".join(canonical(row) for row in lines),
            "explanation":example["explanation"]}


def choose_examples(assignment, candidates):
    examples = assignment.get("examples", [])
    ref = assignment.get("profile")
    hits = {}
    for p in (candidates or {}).get("profiles", {}).get("candidates", []):
        if ref and p["profile_id"] == ref["profile_id"] and p["version"] == ref["version"]:
            hits = {hit["example_id"]:hit["score"] for hit in p["example_hits"]}
            break
    positive = sorted((e for e in examples if e["kind"] == "positive"),
                      key=lambda e: (-hits.get(e["id"], -2), e["id"]))
    negative = sorted((e for e in examples if e["kind"] == "negative"), key=lambda e:e["id"])
    return positive[:2] + negative[:1] if negative else positive[:3]


def compile_prompt(chunk, assignment, candidates=None, tokenizer=None):
    text = source_text(chunk)
    system = SYSTEM_PATH.read_text(encoding="utf-8")
    groups = []
    for s in assignment["selected_schema"]:
        subset = SimpleNamespace(
            classes={c["uri"]:c for c in s["classes"]},
            object_properties={r["uri"]:r for r in s["relations"]},
            datatype_properties={a["uri"]:a for c in s["classes"] for a in c["allowed_attributes"]})
        variables = CORE.build_extraction_variables(text, subset)
        variables.pop("text")  # The source appears once, not once per ontology.
        groups.append({"ontology_id":s["ontology_id"], "version":s["version"],
                       **variables, "ancestor_context":s["ancestor_context"]})
    payload = {"ontology_scope":groups,
               "extraction_instruction":assignment.get("extraction_instruction", ""),
               "exclusion_instruction":assignment.get("exclusion_instruction", ""),
               "heading_context_not_evidence":chunk.get("heading_breadcrumb") or "",
               "examples_not_evidence":[], "current_source":text}
    if "source_segments" in chunk:
        payload["artificial_join_offsets_not_evidence"]=[m["chunk_start"]-1 for m in chunk["source_segments"] if m["separator"]]
        if payload["artificial_join_offsets_not_evidence"]:
            payload["source_join_rule"]="Do not quote across an artificial join; evidence must be a continuous native source slice."
    def render():
        return "Use the following JSON input. CURRENT SOURCE is the current_source field.\n" + canonical(payload)
    max_tokens = int(os.getenv("MAX_EXTRACT_INPUT_TOKENS", "20480"))
    def tokens(prompt):
        return len(tokenizer.encode(system)) + len(tokenizer.encode(prompt)) if tokenizer is not None else None
    user = render()
    size = tokens(user)
    if max_tokens > 0 and size is not None and size > max_tokens:
        raise ExtractionInputError("Frozen schema and source exceed extraction token budget; narrow scope or re-chunk")
    included, omitted = [], []
    selected = choose_examples(assignment, candidates)
    for example in selected:
        payload["examples_not_evidence"].append(example_lines(example))
        candidate = render()
        count = tokens(candidate)
        if max_tokens > 0 and count is not None and count > max_tokens:
            payload["examples_not_evidence"].pop()
            omitted.append({"id":example["id"], "reason":"token budget"})
        else:
            included.append(example["id"])
            user, size = candidate, count
    omitted.extend({"id":e["id"], "reason":"few-shot limit"} for e in assignment.get("examples", [])
                   if e["id"] not in included and all(x["id"] != e["id"] for x in omitted))
    return {"system_prompt":system, "user_prompt":user, "example_ids":included,
            "omitted_examples":omitted, "input_tokens":size, "max_input_tokens":max_tokens,
            "prompt_hash":fingerprint({"system":system, "user":user})}
