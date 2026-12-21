"""Document-first layout overlay using native parsed source and chunkers."""
import re
from .chunks import review_document_snapshot, DocumentNotReady
from .profile_validation import InvalidProfile
from .manual_chunks import BASIS, MAX_TEXT


def parsed_id(session):
    return "parsed-document:"+session["document_id"]


async def parsed_row(rag,session):
    from .review_service import expected_snapshot
    doc_id=session["document_id"]
    expected = expected_snapshot(session)
    status, source = await review_document_snapshot(rag, doc_id, source_revision_hint=expected[0])
    if source != expected:
        raise DocumentNotReady("Native document changed")
    if status.get("status") != "processed":
        raise DocumentNotReady("Apply the chunking strategy to prepare the document first")
    doc=await rag.full_docs.get_by_id(doc_id)
    if not doc or not isinstance(doc.get("content"),str):
        raise DocumentNotReady("Parsed document body unavailable")
    from lightrag.utils_pipeline import strip_lightrag_doc_prefix
    text=strip_lightrag_doc_prefix(doc["content"],doc.get("parse_format"))
    if not text or not text.strip():
        raise DocumentNotReady("Parsed document body empty")
    if len(text)>2_000_000:
        raise InvalidProfile("Document exceeds interactive source limit (2000000 characters)")
    if (await review_document_snapshot(rag, doc_id, source_revision_hint=expected[0]))[1] != expected:
        raise DocumentNotReady("Native document changed during read")
    return {"chunk_id":parsed_id(session),"full_doc_id":doc_id,"content":text,
            "file_path":doc.get("file_path"),"parsed_source_span":{"start":0,"end":len(text),"basis":BASIS}},doc


def range_recipe(row,fp,start,end,rag,meta=None):
    if not 0<=start<end<=len(row["content"]):
        raise InvalidProfile("Invalid source range")
    text=row["content"][start:end]
    if not text.strip() or len(text)>MAX_TEXT:
        raise InvalidProfile("Select 1–32000 nonblank source characters")
    return [{"native_chunk_id":row["chunk_id"],"start":start,"end":end,
             "source_fingerprint":fp,"separator":"","source_kind":"parsed_document",
             **({"chunk_meta":meta} if meta else {})}]


async def rechunk_recipes(rag,row,doc,fp,request):
    from lightrag.chunker import (chunking_by_fixed_token,chunking_by_recursive_character,
        chunking_by_semantic_vector,chunking_by_paragraph_semantic,chunking_by_structure)
    from lightrag.utils import enforce_chunk_token_limit_before_embedding
    from .hybrid_chunking import chunking_by_hierarchical_event
    from starlette.concurrency import run_in_threadpool
    text=row["content"]
    size=request.chunk_token_size
    limit=getattr(rag,"embedding_token_limit",None)
    if limit:
        size=min(size,limit)
    overlap=min(request.overlap,size-1)
    strategy=request.strategy
    args=(rag.tokenizer,text,size)
    if strategy=="V":
        if overlap:
            raise InvalidProfile("V uses semantic boundaries, not overlap; set overlap to zero")
        chunks=await chunking_by_semantic_vector(*args,embedding_func=rag.embedding_func)
    else:
        fn={"F":chunking_by_fixed_token,"R":chunking_by_recursive_character,
            "P":chunking_by_paragraph_semantic,"S":chunking_by_structure,"H":chunking_by_hierarchical_event}[strategy]
        opts={"chunk_overlap_token_size":overlap}
        if strategy=="F":
            opts["_emit_source_span"]=True
        if strategy=="P":
            parsed=doc.get("parsed_data") or {}
            opts.update(blocks_path=parsed.get("blocks_path") or doc.get("blocks_path"),doc_id=row["full_doc_id"])
        if strategy in ("S","H"):
            opts["doc_title"]=doc.get("title") or ""
        chunks=await run_in_threadpool(lambda:fn(*args,**opts))
    if limit:
        chunks=await run_in_threadpool(lambda:enforce_chunk_token_limit_before_embedding(chunks,rag.tokenizer,limit))
    if not chunks or len(chunks)>5000:
        raise InvalidProfile("Rechunk must produce 1–5000 chunks")
    result=[]
    last=-1
    covered=0

    def restore_gap(start, end):
        # S may omit headings or text between native sections. Preserve those
        # exact source ranges instead of rejecting the whole document.
        while start < end:
            stop = min(end, start + MAX_TEXT)
            while len(rag.tokenizer.encode(text[start:stop])) > size and stop > start + 1:
                stop = start + (stop-start)//2
            if text[start:stop].strip():
                result.append(range_recipe(row,fp,start,stop,rag,
                    {"chunking_strategy":strategy}))
            start=stop

    for chunk in chunks:
        content=chunk["content"]
        span=chunk.get("_source_span") or {}
        a,b=span.get("start"),span.get("end")
        if not (type(a) is int and type(b) is int and 0<=a<b<=len(text) and text[a:b]==content and a>last):
            a=text.find(content,last+1)
            if strategy=="S" and content and a<0:
                # S fallback rejoins paragraphs/sentences with normalized
                # whitespace. Match the actual source, never the rebuilt text.
                pattern=r"\s+".join(re.escape(part) for part in content.split())
                found=re.compile(pattern).search(text,last+1) if pattern else None
                if found:
                    a,b=found.span()
            elif a>=0:
                b=a+len(content)
            if not content or a<0 or (strategy!="S" and text.find(content,a+1)>=0):
                raise InvalidProfile("Native chunk has no unambiguous exact source span; use another strategy or manual range")
        last=a
        if a>covered and text[covered:a].strip():
            if strategy != "S":
                raise InvalidProfile("Native strategy omitted source text; use another strategy or manual range")
            # Prefer putting a heading back with its following body. If the
            # source gap is too large, emit bounded source-only ranges.
            if b-covered<=MAX_TEXT and len(rag.tokenizer.encode(text[covered:b]))<=size:
                a=covered
            else:
                restore_gap(covered,a)
        covered=max(covered,b)
        meta={k:chunk[k] for k in ("heading","heading_breadcrumb","section_id","parent_section_id","event_part","event_parts") if k in chunk}
        meta["chunking_strategy"]=strategy
        result.append(range_recipe(row,fp,a,b,rag,meta))
    if text[covered:].strip():
        if strategy != "S":
            raise InvalidProfile("Native strategy omitted trailing source text")
        restore_gap(covered,len(text))
    if len(result)>5000:
        raise InvalidProfile("Rechunk must produce at most 5000 chunks")
    return result
