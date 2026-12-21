"""Immutable native slice recipes, not another document store or chunker."""
from .review_registry import fingerprint, ReviewConflict
from .chunks import DocumentNotReady
from .profile_validation import InvalidProfile

BASIS = "native_parsed_document_unicode_codepoints"
MAX_TEXT = 32000
MAX_PREVIEW = 256000
MAX_SEGMENTS = 256


def document_span(row):
    span = row.get("parsed_source_span")
    if (isinstance(span,dict) and span.get("basis")==BASIS and
        type(span.get("start")) is int and type(span.get("end")) is int and
        span["start"]>=0 and span["end"]-span["start"]==len(row["content"])):
        return span


def check_text(row):
    sidecar=row.get("sidecar") or {}
    if isinstance(sidecar,dict) and sidecar.get("type") in ("image","drawing","table","equation"):
        raise InvalidProfile("Generated multimodal content cannot be manually re-chunked")
    if not row["content"].strip():
        raise InvalidProfile("Blank chunk cannot be re-chunked; use skip")


def original_recipe(row, source_fingerprint):
    check_text(row)
    return [{"native_chunk_id":row["chunk_id"],"start":0,"end":len(row["content"]),
             "source_fingerprint":source_fingerprint,"separator":""}]


def recipe_for(row, fingerprint_fn):
    if "source_segments" not in row:
        return original_recipe(row,fingerprint_fn(row))
    return [{k:m[k] for k in ("native_chunk_id","start","end","source_fingerprint","separator")}
            for m in row["source_segments"]]


def render(recipe, native, fingerprint_fn):
    """Rebuild from native storage, checking every slice and source fingerprint."""
    text=[]
    mappings=[]
    pos=0
    for i,part in enumerate(recipe):
        row=native.get(part["native_chunk_id"])
        if row is None or fingerprint_fn(row)!=part["source_fingerprint"]:
            raise DocumentNotReady("Native source of derived chunk changed; create a new review")
        check_text(row)
        a,b=part["start"],part["end"]
        sep=part["separator"]
        if not 0<=a<b<=len(row["content"]) or sep not in ("","\n") or (i==0 and sep):
            raise DocumentNotReady("Invalid stored source slice")
        text.append(sep)
        pos+=len(sep)
        m={**part,"chunk_start":pos,"chunk_end":pos+b-a}
        span=document_span(row)
        if span:
            m["document_start"]=span["start"]+a
            m["document_end"]=span["start"]+b
        mappings.append(m)
        text.append(row["content"][a:b])
        pos+=b-a
    return "".join(text),mappings


def row_for(cid, recipe, native, fingerprint_fn, tokenizer=None):
    content,mappings=render(recipe,native,fingerprint_fn)
    rows=[native[p["native_chunk_id"]] for p in recipe]
    for mapping,source in zip(mappings,rows):
        # Native block/sidecar metadata describes the original chunk, not a
        # guessed page-level position of this particular slice.
        if source.get("sidecar") is not None:
            mapping["native_sidecar"]=source["sidecar"]
    first=rows[0]
    row={"chunk_id":cid,"full_doc_id":first["full_doc_id"],"content":content,
         "chunk_order_index":first.get("chunk_order_index",0),
         "file_path":first.get("file_path"),"chunking_strategy":"manual",
         "source_segments":mappings}
    # A mixed chapter must not inherit a misleading single heading or sidecar.
    for key in ("heading","heading_breadcrumb","section_id","parent_section_id"):
        if all(r.get(key)==first.get(key) for r in rows) and first.get(key) is not None:
            row[key]=first[key]
    if len(recipe)==1 and recipe[0].get("chunk_meta"):
        row.update(recipe[0]["chunk_meta"])
    if tokenizer is not None:
        row["tokens"]=len(tokenizer.encode(content))
    if all("document_start" in m for m in mappings) and all(
        a["document_end"]==b["document_start"] and not b["separator"]
        for a,b in zip(mappings,mappings[1:])):
        row["parsed_source_span"]={"start":mappings[0]["document_start"],
            "end":mappings[-1]["document_end"],"basis":BASIS}
    return row


def combine(rows, fingerprint_fn):
    """Combine in review order. Trim only provably identical overlapping text.

    Without a common verified coordinate system insert a marked newline, never
    guess overlap by text similarity. Existing intra-recipe joins are retained.
    """
    recipe=[]
    mappings=[]
    text=""
    for row in rows:
        check_text(row)
        parts=row.get("source_segments") or [{**original_recipe(row,fingerprint_fn(row))[0],
            "chunk_start":0,"chunk_end":len(row["content"])}]
        if "source_segments" not in row and document_span(row):
            span=document_span(row)
            parts[0].update(document_start=span["start"],document_end=span["end"])
        for i,m in enumerate(parts):
            p={k:m[k] for k in ("native_chunk_id","start","end","source_fingerprint","separator")}
            piece=row["content"][m["chunk_start"]:m["chunk_end"]]
            doc_start=m.get("document_start")
            doc_end=m.get("document_end")
            sep=p["separator"] if i else ("\n" if recipe else "")
            if recipe and not i:
                previous=mappings[-1]
                same_native=previous["native_chunk_id"]==p["native_chunk_id"]
                verified=doc_start is not None and "document_end" in previous
                if same_native or verified:
                    prior_end=previous["end"] if same_native else previous["document_end"]
                    current_start=p["start"] if same_native else doc_start
                    overlap=prior_end-current_start
                    if overlap>=0:
                        if overlap>len(piece) or overlap>previous["chunk_end"]-previous["chunk_start"]:
                            raise InvalidProfile("Nested or reversed overlapping chunks; adjust a smaller range")
                        if overlap and text[-overlap:]!=piece[:overlap]:
                            raise DocumentNotReady("Overlapping native source text disagrees")
                        if overlap==len(piece):
                            continue
                        p["start"]+=overlap
                        piece=piece[overlap:]
                        if doc_start is not None:
                            doc_start+=overlap
                        sep=""
            p["separator"]=sep
            start=len(text)+len(sep)
            text+=sep+piece
            entry={**p,"chunk_start":start,"chunk_end":len(text)}
            if doc_start is not None:
                entry.update(document_start=doc_start,document_end=doc_end)
            mappings.append(entry)
            recipe.append(p)
            if len(text)>MAX_PREVIEW or len(recipe)>MAX_SEGMENTS:
                raise InvalidProfile("Manual edit preview exceeds 256000 characters or 256 native slices")
    return text,mappings


def partition(text,mappings,cuts):
    if cuts!=sorted(set(cuts)) or any(not 0<c<len(text) for c in cuts):
        raise InvalidProfile("Cuts must be strictly increasing Unicode codepoint offsets inside preview")
    output=[]
    for a,b in zip([0,*cuts],[*cuts,len(text)]):
        parts=[]
        for m in mappings:
            left=max(a,m["chunk_start"])
            right=min(b,m["chunk_end"])
            if left>=right:
                continue
            p={k:m[k] for k in ("native_chunk_id","source_fingerprint","separator")}
            p.update(start=m["start"]+left-m["chunk_start"],end=m["start"]+right-m["chunk_start"])
            if not parts:
                p["separator"]=""
            parts.append(p)
        if not parts or not text[a:b].strip():
            raise InvalidProfile("Each new chunk must contain nonblank source text")
        size=sum(p["end"]-p["start"]+len(p["separator"]) for p in parts)
        if size>MAX_TEXT:
            raise InvalidProfile("Each new chunk must be at most 32000 characters; add a split")
        output.append(parts)
    return output


def evidence_native_spans(mappings, spans):
    """Map exact quotes to native source slices. Reject any artificial join."""
    result=[]
    for span in spans:
        start,end=span["start"],span["end"]
        covered=start
        origins=[]
        for m in mappings:
            a=max(start,m["chunk_start"]); b=min(end,m["chunk_end"])
            if a>=b:
                continue
            if a!=covered:
                break
            item={"native_chunk_id":m["native_chunk_id"],"source_fingerprint":m["source_fingerprint"],
                  "start":m["start"]+a-m["chunk_start"],"end":m["start"]+b-m["chunk_start"]}
            if m.get("source_kind") or m["native_chunk_id"].startswith("parsed-document:"):
                item["source_kind"]="parsed_document"
            if "document_start" in m:
                item.update(document_start=m["document_start"]+a-m["chunk_start"],
                            document_end=m["document_start"]+b-m["chunk_start"])
            origins.append(item)
            covered=b
        if covered==end:
            result.append({"span":span,"native_spans":origins})
    return result
