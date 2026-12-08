"""Run inside the image with --network none and the real non-root UID."""
import importlib
import json
from pathlib import Path
import faiss
import numpy as np
import rdflib
import tiktoken

for name in ("lightrag.api.lightrag_server","unstruct_to_onto.routes",
             "unstruct_to_onto.native_upload","unstruct_to_onto.graph_projection",
             "unstruct_to_onto.trustgraph_core.vector_store"):
    module=importlib.import_module(name)
    print(name,module.__file__)
    assert Path(module.__file__).is_relative_to(Path("/app")),module.__file__

index=faiss.IndexFlatIP(2)
index.add(np.array([[1,0]],dtype="float32"))
assert index.search(np.array([[1,0]],dtype="float32"),1)[1].tolist()==[[0]]
for name in ("cl100k_base","o200k_base","p50k_base","r50k_base"):
    assert tiktoken.get_encoding(name).encode("离线文档测试")
from unstruct_to_onto.ontology_schema import parse_ttl
_,schema=parse_ttl("smoke",Path("/app/ontology-smoke/examples/device.ttl").read_bytes())
assert schema["matchable"],schema["issues"]
# Exercise the real pinned heading detector and recursive splitter, not mocks.
from unstruct_to_onto.hybrid_chunking import chunking_by_hierarchical_event, retain_exact_source_spans
sample="前导摘要。\n\n# 一、事件\n\n"+("设备检查正常。"+ "温度记录已核对。")*40+"\n\n## （一）细节\n记录甲。\n\n# 二、事件\n记录乙。"
hrows=chunking_by_hierarchical_event(tiktoken.get_encoding("cl100k_base"),sample,64,chunk_overlap_token_size=4)
assert hrows and hrows[0]["content"]=="前导摘要。"
assert len({r["section_id"] for r in hrows})>=4
assert max(r["tokens"] for r in hrows)<=64
retain_exact_source_spans(hrows,sample)
assert all(sample[r["parsed_source_span"]["start"]:r["parsed_source_span"]["end"]]==r["content"] for r in hrows)
web=Path("/app/lightrag/api/webui")
assert (web/"index.html").stat().st_size>0
assert any((web/"assets").glob("*.js"))
print(json.dumps({"faiss":faiss.__version__,"rdflib":rdflib.__version__,
    "numpy":np.__version__,"offline_tokenizers":4,"native_h_chunks":len(hrows),"webui":True}))
