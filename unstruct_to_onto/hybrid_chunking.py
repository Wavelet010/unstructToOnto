"""H composes the pinned native S heading parser and R splitter.

An event is one detected heading interval (including its own heading line),
not an inferred semantic event. The parent stack is positional, not keyed
by heading text. Native hard token fallback and sidecar backfill are reused.
"""


def event_regions(content, headings):
    """Return (start,end,heading,ancestors) with full non-overlapping coverage."""
    starts = [h.start for h in headings]
    if starts != sorted(set(starts)) or any(not 0 <= p < len(content) for p in starts):
        raise ValueError("Invalid native heading offsets")
    if not starts or starts[0] > 0:
        yield 0, starts[0] if starts else len(content), None, ()
    stack = []
    for i,h in enumerate(headings):
        while stack and stack[-1].level >= h.level:
            stack.pop()
        yield h.start, starts[i+1] if i+1<len(starts) else len(content), h, tuple(stack)
        stack.append(h)


def verify_pieces(text, pieces, tokenizer, limit):
    """Fail closed if a native split loses text, exceeds cap or invents offsets."""
    covered = 0
    last_start = -1
    for piece in pieces:
        span = piece.get("_source_span")
        if not isinstance(span,dict) or type(span.get("start")) is not int or type(span.get("end")) is not int:
            raise ValueError("Native event split did not retain an exact source span")
        start,end=span["start"],span["end"]
        if not 0<=start<end<=len(text) or text[start:end]!=piece["content"]:
            raise ValueError("Native event split changed source text")
        if start<=last_start:
            raise ValueError("Native event split offsets are not increasing")
        last_start=start
        if start>covered and text[covered:start].strip():
            raise ValueError("Native event split omitted non-whitespace text")
        if len(tokenizer.encode(piece["content"]))>limit:
            raise ValueError("Native event split exceeds token limit")
        covered=max(covered,end)
    if text[covered:].strip():
        raise ValueError("Native event split omitted trailing text")


def chunking_by_hierarchical_event(tokenizer, content, chunk_token_size, *,
        chunk_overlap_token_size=0, doc_title="", max_heading_level=None, heading_levels=None):
    from lightrag.edp.chunk_strategy_s import resolve_structure_headings, _Section, _make_chunk
    from lightrag.chunker import chunking_by_recursive_character
    from lightrag.utils import enforce_chunk_token_limit_before_embedding
    if not content.strip():
        return []
    if not 0<=chunk_overlap_token_size<chunk_token_size:
        raise ValueError("H overlap must be less than chunk size")
    headings=resolve_structure_headings(content,heading_levels=heading_levels,max_heading_level=max_heading_level)
    result=[]
    for start,end,h,parents in event_regions(content,headings):
        text=content[start:end]
        if not text.strip():
            continue
        section_id=f"h:{start}"
        parent_id=f"h:{parents[-1].start}" if parents else ""
        section=_Section(heading=h.text if h else "",parent_headings=[p.text for p in parents],
            level=h.level if h else 0,text=text,start=start,end=end,
            full_heading=h.full_text if h else "",parent_full_headings=[p.full_text for p in parents])
        if len(tokenizer.encode(text.strip()))<=chunk_token_size:
            left=len(text)-len(text.lstrip())
            right=len(text.rstrip())
            pieces=[{"content":text[left:right],"_source_span":{"start":left,"end":right}}]
        else:
            # Original R handles token-aware recursion and precise offsets.
            pieces=chunking_by_recursive_character(tokenizer,text,chunk_token_size,
                chunk_overlap_token_size=chunk_overlap_token_size,
                separators=["\n\n","\n","。","！","？","；","，"," ",""])
            pieces=enforce_chunk_token_limit_before_embedding(pieces,tokenizer,chunk_token_size)
        verify_pieces(text,pieces,tokenizer,chunk_token_size)
        for part,piece in enumerate(pieces,1):
            span=piece["_source_span"]
            item=_make_chunk(section,piece["content"],split_type="hierarchical_event",
                section_id=section_id,parent_section_id=parent_id)
            item.update(tokens=len(tokenizer.encode(item["content"])),chunk_order_index=len(result),
                chunking_strategy="H",event_part=part,event_parts=len(pieces),
                _source_span={"start":start+span["start"],"end":start+span["end"]})
            result.append(item)
    return result


def retain_exact_source_spans(rows, parsed_text):
    """After native splitting, keep only verified offsets into parsed text.

    Native _source_span is otherwise removed by build_chunks_dict_from_chunking_result.
    For H this is mandatory. Other native modes may have no trustworthy span.
    """
    for row in rows:
        span=row.get("_source_span")
        sidecar=row.get("sidecar") or {}
        generated=isinstance(sidecar,dict) and sidecar.get("type") in ("image","drawing","table","equation")
        exact=(not generated and isinstance(span,dict) and type(span.get("start")) is int and type(span.get("end")) is int
               and 0<=span["start"]<span["end"]<=len(parsed_text)
               and parsed_text[span["start"]:span["end"]]==row.get("content"))
        if exact:
            row["parsed_source_span"]={"start":span["start"],"end":span["end"],
                                       "basis":"native_parsed_document_unicode_codepoints"}
        else:
            row.pop("parsed_source_span",None)
            if row.get("chunking_strategy")=="H":
                raise ValueError("H chunk lost its verified parsed-source span")
