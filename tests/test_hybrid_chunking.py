"""Contract tests for the H composition; native image check exercises actual S/R."""
from types import SimpleNamespace, ModuleType
import sys

import pytest

from unstruct_to_onto.hybrid_chunking import (
    event_regions, verify_pieces, retain_exact_source_spans,
    chunking_by_hierarchical_event,
)


class CharacterTokenizer:
    def encode(self, text):
        return list(text)


def heading(start, level, text):
    return SimpleNamespace(start=start, level=level, text=text, full_text=text)


def piece(text, start, end):
    return {"content":text[start:end], "_source_span":{"start":start,"end":end}}


def test_event_regions_leading_text_repeated_heading_and_ancestors():
    text="摘要\n一、事件\n（一）观察\n二、事件\n（一）观察\n结束"
    headings=[heading(text.index("一、事件"),1,"事件"),
              heading(text.index("（一）观察"),2,"观察"),
              heading(text.index("二、事件"),1,"事件"),
              heading(text.rindex("（一）观察"),2,"观察")]
    regions=list(event_regions(text,headings))
    assert "".join(text[a:b] for a,b,_,_ in regions)==text
    assert regions[0][2:] == (None,())
    assert regions[2][3]==(headings[0],)
    assert regions[4][3]==(headings[2],)
    assert regions[2][3]!=regions[4][3]


@pytest.mark.parametrize("bad",["gap","changed","oversize","reverse","missing"])
def test_verify_native_split_rejects_lost_or_unverified_text(bad):
    text="abcdefgh"
    pieces=[piece(text,0,4),piece(text,4,8)]
    if bad=="gap": pieces[1]=piece(text,5,8)
    if bad=="changed": pieces[1]["content"]="xxxx"
    if bad=="oversize": pieces=[piece(text,0,8)]
    if bad=="reverse": pieces.reverse()
    if bad=="missing": pieces[1].pop("_source_span")
    with pytest.raises(ValueError):
        verify_pieces(text,pieces,CharacterTokenizer(),4)


def test_verified_native_overlap_and_document_mapping():
    text="abcdefgh"
    pieces=[piece(text,0,4),piece(text,3,7),piece(text,6,8)]
    verify_pieces(text,pieces,CharacterTokenizer(),4)
    retain_exact_source_spans(pieces,text)
    assert pieces[1]["parsed_source_span"]=={
        "start":3,"end":7,"basis":"native_parsed_document_unicode_codepoints"}
    rows=[{"content":"invented","_source_span":{"start":0,"end":4}},
          {**piece(text,0,4),"sidecar":{"type":"drawing"}}]
    retain_exact_source_spans(rows,text)
    assert all("parsed_source_span" not in r for r in rows)
    with pytest.raises(ValueError,match="H chunk lost"):
        retain_exact_source_spans([{"content":"invented","chunking_strategy":"H"}],text)


def test_h_calls_native_heading_and_split_contracts(monkeypatch):
    # These spies are not a replacement production chunker. Real native calls
    # are checked by deploy/check-offline-image.py in the private-source image.
    text="摘要\n一、甲\nabcdefghij\n二、甲\n完成"
    h1=heading(text.index("一、甲"),1,"甲")
    h2=heading(text.index("二、甲"),1,"甲")
    calls=[]
    def resolve(content,**kwargs):
        calls.append(("headings",content,kwargs))
        return [h1,h2]
    def split(tokenizer,content,size,**kwargs):
        calls.append(("R",content,size,kwargs))
        return [piece(content,a,min(a+size,len(content))) for a in range(0,len(content),size)]
    def cap(rows,tokenizer,size):
        calls.append(("cap",size))
        return rows
    def make(section,content,**kwargs):
        return {"content":content,"heading":section.heading,**kwargs}
    modules={"lightrag":{},"lightrag.edp":{},
             "lightrag.edp.chunk_strategy_s":{"resolve_structure_headings":resolve,"_Section":SimpleNamespace,"_make_chunk":make},
             "lightrag.chunker":{"chunking_by_recursive_character":split},
             "lightrag.utils":{"enforce_chunk_token_limit_before_embedding":cap}}
    for name,attrs in modules.items():
        m=ModuleType(name)
        m.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules,name,m)
    rows=chunking_by_hierarchical_event(CharacterTokenizer(),text,10,max_heading_level=3)
    assert calls[0][0]=="headings" and calls[0][2]["max_heading_level"]==3
    assert [c[0] for c in calls]==["headings","R","cap"]
    assert rows[0]["content"]=="摘要"
    assert len({r["section_id"] for r in rows})==3
    assert all(r["tokens"]<=10 and r["chunking_strategy"]=="H" for r in rows)
    retain_exact_source_spans(rows,text)
    assert all(text[r["parsed_source_span"]["start"]:r["parsed_source_span"]["end"]]==r["content"] for r in rows)
