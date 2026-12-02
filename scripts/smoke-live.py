"""Real-server, non-destructive-by-default M1-M7 integration check.

Requires actual native LightRAG running with an Embedding model and extract role.
No fake model responses, no bypass of native upload. Creates uniquely named
test objects only when --allow-write is explicit. Never deletes existing data.
"""
import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import quote

import httpx
from rdflib import Graph, URIRef, RDF, XSD

ROOT = Path(__file__).resolve().parents[1]
URI = "https://example.org/device#"
ACTIVE = {"queued","running","cancel_requested"}


def batches(values,size):
    for offset in range(0,len(values),size):
        yield values[offset:offset+size]


def generate_report(run_id):
    # Repeated natural-language section structure, unique business identifiers.
    # All facts are fictional civil equipment; no customer/private documents.
    sections = [f"园区设备巡检周报（验收编号 {run_id}）\n本报告仅记录已经完成的设备检查。\n"]
    expected = {}
    for i in range(1,13):
        did = f"SM-{run_id}-{i:02d}"
        temp = 26 + i / 2
        expected[did] = temp
        sections.append(
            f"\n第{i}项 已完成的现场巡检\n"
            f"设备 {did} 位于区域 Z-{i:02d}，本次测量温度为{temp}℃。设备编号为 {did}。\n"
            "记录员已复核原始测量记录，本段为已发生的观测，不包含预测值。"
            "现场巡视按常规流程进行，后续计划另列，不应将计划当作已经执行的事实。\n")
    return "".join(sections),expected


class Smoke:
    def __init__(self,args):
        self.args=args
        self.base=args.url.rstrip("/")
        headers={}
        if os.getenv("LIGHTRAG_API_KEY"):
            headers["X-API-Key"]=os.environ["LIGHTRAG_API_KEY"]
        if os.getenv("LIGHTRAG_API_TOKEN"):
            headers["Authorization"]="Bearer "+os.environ["LIGHTRAG_API_TOKEN"]
        self.client=httpx.Client(headers=headers,timeout=120.0)
        self.deadline=time.monotonic()+args.timeout
        self.run_id=uuid.uuid4().hex[:8]
        self.out=Path(args.output or ("smoke-"+self.run_id))
        self.out.mkdir(parents=True,exist_ok=False)
        self.report={"run_id":self.run_id,"stages":{}}
        self.ontology_id="smoke-"+self.run_id
        self.profile_id="smoke-profile-"+self.run_id

    def save(self,name,data):
        (self.out/name).write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")

    def req(self,method,path,**kwargs):
        response=self.client.request(method,self.base+path,**kwargs)
        renewal=response.headers.get("x-new-token")
        if renewal:
            self.client.headers["Authorization"]="Bearer "+renewal
        if response.status_code>=400:
            # Only status/path: don't leak provider details or bearer credentials.
            raise RuntimeError(f"{method} {path} failed HTTP {response.status_code}")
        return response

    def json(self,method,path,**kwargs):
        return self.req(method,path,**kwargs).json()

    def poll(self,description,callback):
        while time.monotonic()<self.deadline:
            value=callback()
            if value is not None:
                return value
            time.sleep(2)
        raise TimeoutError(description+" timed out")

    def stage(self,name,data):
        self.report["stages"][name]=data
        self.save("report.json",self.report)
        print(name,json.dumps(data,ensure_ascii=False),flush=True)

    def execute(self):
        auth=self.json("GET","/auth-status")
        if not self.client.headers.get("Authorization") and auth.get("access_token"):
            self.client.headers["Authorization"]="Bearer "+auth["access_token"]
        self.req("GET","/ontology/schemas")
        self.stage("native_api",{"ok":True})
        schema=self.json("POST","/ontology/schemas",data={"ontology_id":self.ontology_id},
                 files={"file":("device.ttl",(ROOT/"examples/device.ttl").read_bytes(),"text/turtle")})
        if not schema["matchable"]:
            raise RuntimeError("Smoke ontology is incompatible")
        self.stage("schema",{"id":self.ontology_id,"version":schema["version"]})
        template=json.loads((ROOT/"examples/inspection-profile.json").read_text(encoding="utf-8"))["config"]
        # Rebind the example fixture to this run's isolated ontology ID/version.
        for s in template["ontologies"]:
            s.update(ontology_id=self.ontology_id,version=schema["version"])
        for e in template["examples"]:
            for item in e["result"]["entities"]+e["result"]["relations"]:
                item["ontology_id"]=self.ontology_id
        profile=self.json("PUT","/ontology/profiles/"+self.profile_id,json={"config":template})
        self.stage("profile",{"id":self.profile_id,"version":profile["version"]})
        text,expected=generate_report(self.run_id)
        (self.out/"input.txt").write_text(text,encoding="utf-8")
        self.save("expected.json",expected)
        plan={"scope":[{"ontology_id":self.ontology_id,"version":schema["version"]}],
              "review":{"ontology_ids":[self.ontology_id],"mode":"fixed","fixed_profile":{"profile_id":self.profile_id,"version":profile["version"]}},
              "operation":"match"}
        upload=self.json("POST","/documents/upload",data={"ontology_plan":json.dumps(plan),
            "chunking":json.dumps({"strategy":"fixed_token","params":{"chunk_token_size":320,"chunk_overlap_token_size":40}})},
            files={"file":("smoke-"+self.run_id+".txt",text.encode("utf-8"),"text/plain")})
        if upload.get("status")!="success" or not upload.get("track_id"):
            raise RuntimeError("Native upload not accepted")
        track=upload["track_id"]
        def document():
            docs=self.json("GET","/documents/track_status/"+quote(track,safe=""))["documents"]
            for doc in docs:
                if doc["status"].lower()=="failed":
                    raise RuntimeError("Native parser/chunking failed")
                if doc["status"].lower()=="processed":
                    if not (doc.get("metadata") or {}).get("skip_kg"):
                        raise RuntimeError("Native skip_graph metadata missing")
                    return doc
            return None
        doc=self.poll("Native document preparation",document)
        def handoff():
            row=self.json("GET","/ontology/uploads/"+quote(track,safe=""))
            if row["state"]=="failed":raise RuntimeError("Upload handoff failed")
            if row["state"]=="linked" and row["job"]["state"] not in ACTIVE:return row
            return None
        linked=self.poll("Native ontology upload handoff",handoff)
        self.save("upload-handoff.json",linked)
        if linked["document_id"]!=doc["id"]:raise RuntimeError("Handoff document mismatch")
        doc_path="/ontology/documents/"+quote(doc["id"],safe="")
        # Native chunks are read independently and used to recheck every quote.
        raw={}
        offset=0
        while True:
            page=self.json("GET",doc_path+f"/chunks?offset={offset}&limit=100")
            for row in page["chunks"]:
                raw[row["chunk_id"]]=row["content"]
            offset+=len(page["chunks"])
            if offset>=page["total"]:break
            if not page["chunks"]:raise RuntimeError("Native chunk pagination stalled")
        if len(raw)<2:
            raise RuntimeError("Long-text smoke must contain multiple chunks")
        self.stage("native_chunks",{"document_id":doc["id"],"track_id":track,"count":len(raw)})
        rid=linked["review_id"]
        path="/ontology/reviews/"+rid
        self.stage("review",{"review_id":rid})
        def job(operation):
            created=self.json("POST",path+"/jobs",json={"operation":operation})
            jid=created["job_id"]
            def current():
                j=self.json("GET",path+"/jobs/"+jid)
                print("job",operation,j["state"],j["phase"],j["progress"],flush=True)
                return j if j["state"] not in ACTIVE else None
            result=self.poll("Document job "+operation,current)
            self.save(operation+"-job.json",result)
            return result
        matched=linked["job"]
        self.save("match-job.json",matched)
        if matched["state"] not in {"awaiting_review","completed"}:
            raise RuntimeError("Matching job failed; inspect match-job.json")
        candidates=[]
        for offset in range(0,len(raw),100):
            page=self.json("GET",path+f"/chunks?offset={offset}&limit=100")
            candidates.extend(page["chunks"])
        self.save("matching.json",candidates)
        first=next((r for r in candidates if r["review"]["state"]=="draft"),None)
        if first is None or not any(r["review"]["candidates"] and r["review"]["candidates"]["ontology"]["candidates"] for r in candidates):
            raise RuntimeError("No actual ontology match candidates")
        cid=first["chunk"]["chunk_id"]
        prompt=self.json("GET",path+"/chunks/"+quote(cid,safe="")+"/prompt")
        self.save("prompt.json",prompt)
        # Verify human override path on one chunk: explicitly apply the saved
        # profile, then confirm it. The automatic job must preserve it.
        manual=self.json("PUT",path+"/chunks/"+quote(cid,safe=""),json={
            "expected_revision":first["review"]["revision"],"action":"profile",
            "profile":{"profile_id":self.profile_id,"version":profile["version"]}})
        confirmed=self.json("PUT",path+"/chunks/"+quote(cid,safe=""),json={
            "expected_revision":manual["revision"],"action":"confirm"})
        self.stage("matching_review",{"candidate_chunks":len(candidates),"manual_chunk":cid,"revision":confirmed["revision"]})
        extraction=job("auto")
        if extraction["state"]!="completed":
            raise RuntimeError("Extraction did not complete; inspect auto-job.json and actual history")
        self.stage("extraction",extraction["progress"])
        rule={"ontology_id":self.ontology_id,"version":schema["version"],"class_uri":URI+"Device","key_attributes":[URI+"deviceId"]}
        result=self.json("POST",path+"/fusion",json={"identity_rules":[rule]})
        self.save("fusion-preview.json",result)
        body={"identity_rules":[rule],"expected_snapshot_id":result["snapshot_id"]}
        exported=self.req("POST",path+"/export?format=json",json=body)
        (self.out/"ontology-instances.json").write_bytes(exported.content)
        if exported.json()!=result:raise RuntimeError("JSON export differs from preview")
        ttl=self.req("POST",path+"/export?format=ttl",json=body)
        (self.out/"ontology-instances.ttl").write_bytes(ttl.content)
        graph=Graph().parse(data=ttl.text,format="turtle")
        projected=self.json("POST",path+"/graph",json=body)
        self.save("graph-projection.json",projected)
        if projected["snapshot_id"]!=result["snapshot_id"] or {e["id"] for e in projected["edges"]}!={e["id"] for e in result["relations"]}:
            raise RuntimeError("Graph projection differs from fusion snapshot")
        if not result["complete"]:raise RuntimeError("Incomplete export")
        observed={}
        evidence_count=0
        def verify(evs):
            nonlocal evidence_count
            for e in evs:
                source=raw[e["chunk_id"]]
                if not e["spans"] or any(source[s["start"]:s["end"]]!=e["quote"] for s in e["spans"]):
                    raise RuntimeError("Evidence offset mismatch")
                evidence_count+=1
        for entity in result["entities"]:
            verify(entity["evidence"])
            attrs={a["uri"]:a["values"] for a in entity["attributes"]}
            for a in attrs.values():
                for v in a:verify(v["evidence"])
            ids={v["value"] for v in attrs.get(URI+"deviceId",[])}
            temps={v["value"] for v in attrs.get(URI+"temperature",[]) if type(v["value"]) in (int,float)}
            for did in ids:
                observed.setdefault(did,set()).update(temps)
        for relation in result["relations"]:verify(relation["evidence"])
        correct=[k for k,v in expected.items() if v in observed.get(k,set())]
        self.stage("export",{"entities":len(result["entities"]),"relations":len(result["relations"]),
            "rdf_triples":len(graph),"evidence_count":evidence_count,
            "expected_device_temperature_pairs":len(expected),"matched_pairs":len(correct),
            "missing_pairs":sorted(set(expected)-set(correct))})
        if not evidence_count or not result["relations"] or not correct:
            raise RuntimeError("Actual output lacks expected facts or evidence")
        # Distinguish basic integration from quality. Report all missed facts;
        # require complete gold-pair coverage only on explicit request.
        self.report["integration_passed"]=True
        self.report["gold_pair_coverage"]=len(correct)/len(expected)
        self.report["quality_passed"]=len(correct)==len(expected)
        self.save("report.json",self.report)
        if self.args.require_full_gold and not self.report["quality_passed"]:
            raise RuntimeError("Gold pair coverage is below 100%")
        print("Results:",self.out,flush=True)

    def close(self):
        self.client.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url",default="http://127.0.0.1:9621")
    parser.add_argument("--output",help="New directory for real smoke artifacts")
    parser.add_argument("--timeout",type=int,default=3600)
    parser.add_argument("--allow-write",action="store_true",help="Create uniquely named smoke records on the selected server")
    parser.add_argument("--require-full-gold",action="store_true")
    args=parser.parse_args()
    if not args.allow_write:
        parser.error("This test uploads synthetic data; pass --allow-write on a test workspace")
    smoke=Smoke(args)
    try:
        smoke.execute()
    except Exception as exc:
        smoke.report["error"]=f"{type(exc).__name__}: {exc}"
        smoke.save("report.json",smoke.report)
        print(smoke.report["error"],file=sys.stderr)
        return 1
    finally:
        smoke.close()
    return 0


if __name__=="__main__":
    raise SystemExit(main())
