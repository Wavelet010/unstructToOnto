"""Supplement validated facts from the same unchanged chunk and assignment."""
from copy import deepcopy
from collections import defaultdict
from .review_registry import fingerprint


def merge_results(previous, incoming, prior_attempt_id):
    """Match only unique same-type/name entities with overlapping evidence."""
    old, new = deepcopy(previous), deepcopy(incoming)
    def mark(evidence):
        evidence.setdefault("origin_attempt_id", prior_attempt_id)
        for part in evidence.get("fragments", []):
            mark(part)
    for e in old["entities"]:
        mark(e["evidence"])
        for alias in e.get("aliases", []):
            mark(alias["evidence"])
        for a in e["attributes"]:
            mark(a["evidence"])
    for r in old["relations"]:
        mark(r["evidence"])
    def key(e):
        return (e["ontology_id"], e["class_uri"], e["name"])
    def intervals(e):
        ev=e["evidence"]
        return [s for q in ev.get("fragments", [ev]) for s in q["spans"]]
    def overlap(a,b):
        return any(x["start"] < y["end"] and y["start"] < x["end"]
                   for x in intervals(a) for y in intervals(b))
    groups=defaultdict(list)
    new_counts=defaultdict(int)
    for e in old["entities"]:
        groups[key(e)].append(e)
    for e in new["entities"]:
        new_counts[key(e)] += 1
    used={e["id"] for e in old["entities"]}
    remap={}
    for e in new["entities"]:
        candidates=[x for x in groups[key(e)] if overlap(x,e)]
        if len(candidates)==1 and new_counts[key(e)]==1:
            target=candidates[0]
            remap[e["id"]]=target["id"]
            target.setdefault("aliases", []).append({"name":e["name"],"evidence":e["evidence"]})
            target["aliases"].extend(e.get("aliases", []))
            target["attributes"].extend(e["attributes"])
            target["attributes"]=list({fingerprint(a):a for a in target["attributes"]}.values())
        else:
            local=e["id"]
            if local in used:
                local="supplement-"+fingerprint([prior_attempt_id,e])[:24]
                while local in used:
                    local += "-2"
            remap[e["id"]]=local
            e["id"]=local
            used.add(local)
            old["entities"].append(e)
    for r in new["relations"]:
        r["source"]=remap[r["source"]]
        r["target"]=remap[r["target"]]
        old["relations"].append(r)
    old["relations"]=list({fingerprint(r):r for r in old["relations"]}.values())
    old.pop("diagnostics", None)
    old.pop("complete", None)
    if not new.get("complete", True):
        old["complete"]=False
        old["diagnostics"]=new["diagnostics"]
    return old
