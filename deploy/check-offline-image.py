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
web=Path("/app/lightrag/api/webui")
assert (web/"index.html").stat().st_size>0
assert any((web/"assets").glob("*.js"))
print(json.dumps({"faiss":faiss.__version__,"rdflib":rdflib.__version__,
    "numpy":np.__version__,"offline_tokenizers":4,"webui":True}))
