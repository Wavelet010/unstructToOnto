"""Stage the exact committed two-source integration without editing a checkout.

Build only from Git archives and the committed patch chain. Local .env, data,
credentials, node_modules, venv and untracked source cannot leak into the bundle.
"""
import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

PIN = "47f67ae9dd9c20542e4fb772cf8779b953c25c3a"


def git(repo,*args):
    return subprocess.check_output(["git","-C",str(repo),*args])


def archive(repo,revision,paths,dest):
    dest.mkdir(parents=True,exist_ok=True)
    # Git archives are generated from local trusted repositories, never from
    # uploaded tar files. The temporary archive contains only tracked paths.
    with tempfile.TemporaryFile() as stream:
        subprocess.run(["git","-C",str(repo),"archive",revision,*paths],stdout=stream,check=True)
        stream.seek(0)
        subprocess.run(["tar","-xf","-","-C",str(dest)],stdin=stream,check=True)


def compose_from_native(source,image):
    before="""    image: ghcr.io/hkuds/lightrag:latest
    build:
      context: .
      dockerfile: Dockerfile
      tags:
        - ghcr.io/hkuds/lightrag:latest"""
    if source.count(before)!=1:
        raise RuntimeError("Native compose build declaration changed")
    result=source.replace(before,f"    image: {image}\n    pull_policy: never\n    env_file:\n      - .env")
    for old,new in [
        ('"${HOST:-0.0.0.0}:${PORT:-9621}:9621"','"${BIND_HOST:-127.0.0.1}:${PORT:-9621}:9621"'),
        ('      - ./.env:/app/.env\n',''),
    ]:
        if result.count(old)!=1:
            raise RuntimeError("Native compose mount/port declaration changed")
        result=result.replace(old,new)
    return result


def stage(root,dest,arch):
    root=root.resolve()
    upstream=root/"upstream/lightrag-edp"
    revision=git(root,"rev-parse","HEAD").decode().strip()
    if git(upstream,"rev-parse","HEAD").decode().strip()!=PIN:
        raise RuntimeError("Initialize the pinned LightRAG submodule")
    if dest.exists():
        raise FileExistsError(dest)
    dest.mkdir(parents=True)
    native=dest/"native"
    own=dest/"integration"
    archive(upstream,PIN,["fixed-pkg/lightrag"],native)
    archive(root,revision,["patches","unstruct_to_onto","requirements-ontology.txt","licenses",
        "THIRD_PARTY_NOTICES.md","deploy","scripts/smoke-live.py","examples"],own)
    subprocess.run(["git","-C",str(native),"init","-q"],check=True)
    for patch in sorted((own/"patches").glob("*.patch")):
        for args in (["--check"],[]):
            subprocess.run(["git","-C",str(native),"apply",*args,str(patch.resolve())],check=True)
    src=native/"fixed-pkg/lightrag"
    dockerfile=src/"docker/Dockerfile"
    if not dockerfile.is_file():
        raise RuntimeError("Pinned native Dockerfile missing")
    # Retain original Docker build and lockfile; make full TS typecheck a
    # mandatory gate before Vite. No alternate frontend installation.
    text=dockerfile.read_text()
    old="    && bun run build"
    if text.count(old)!=1:
        raise RuntimeError("Native frontend build declaration changed")
    dockerfile.write_text(text.replace(old,"    && bun run tsc --noEmit \\\n"+old))
    image=f"unstruct-to-onto:{revision[:12]}-{arch}"
    output=dest/"bundle"
    output.mkdir()
    (output/"compose.yaml").write_text(compose_from_native((src/"docker/docker-compose.yml").read_text(),image))
    (output/".env.example").write_text((src/"deploy/env.example").read_text()+"\n# Host-side bind address (set deliberately for remote access)\nBIND_HOST=127.0.0.1\n")
    for name in ("deploy-offline.sh","README-offline.md"):
        shutil.copy2(own/"deploy"/name,output/name)
    meta={"revision":revision,"lightrag_revision":PIN,"platform":"linux/"+arch,"image":image}
    (output/"build-info.json").write_text(json.dumps(meta,indent=2)+"\n")
    # Only selected integration files in the final overlay build context.
    overlay=dest/"overlay"
    overlay.mkdir()
    for name in ("unstruct_to_onto","licenses","examples"):
        shutil.copytree(own/name,overlay/name)
    for name in ("requirements-ontology.txt","THIRD_PARTY_NOTICES.md"):
        shutil.copy2(own/name,overlay/name)
    shutil.copytree(own/"scripts",overlay/"scripts")
    for name in ("Dockerfile.ontology","check-offline-image.py"):
        shutil.copy2(own/"deploy"/name,overlay/name)
    return meta


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination",type=Path)
    parser.add_argument("--arch",choices=("amd64","arm64"),required=True)
    args=parser.parse_args()
    print(json.dumps(stage(Path(__file__).resolve().parents[1],args.destination.resolve(),args.arch)))
