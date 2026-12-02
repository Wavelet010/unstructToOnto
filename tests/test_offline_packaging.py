"""Exercise real Git archive/patch staging and shell guards, not a Docker build."""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import pytest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("stage_offline",ROOT/"scripts/stage-offline.py")
module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
NATIVE_COMPOSE="""services:
  lightrag:
    image: ghcr.io/hkuds/lightrag:latest
    build:
      context: .
      dockerfile: Dockerfile
      tags:
        - ghcr.io/hkuds/lightrag:latest
    ports:
      - "${HOST:-0.0.0.0}:${PORT:-9621}:9621"
    volumes:
      - ./data/rag_storage:/app/data/rag_storage
      - ./data/inputs:/app/data/inputs
      - ./data/prompts:/app/data/prompts
      - ./.env:/app/.env
    extra_hosts:
      - "host.docker.internal:host-gateway"
    environment:
      HOST: "0.0.0.0"
      PORT: "9621"
"""


def git(repo,*args):
    return subprocess.check_output(["git","-C",str(repo),*args],stderr=subprocess.STDOUT).decode().strip()


def init(repo):
    repo.mkdir(parents=True,exist_ok=True)
    git(repo,"init","-q")
    git(repo,"config","user.name","Test")
    git(repo,"config","user.email","test@example.invalid")


def write(root,name,content):
    path=root/name
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(content)
    return path


def commit(repo):
    git(repo,"add","-A")
    git(repo,"commit","-qm","fixture")
    return git(repo,"rev-parse","HEAD")


@pytest.fixture
def project(tmp_path,monkeypatch):
    root=tmp_path/"project"
    init(root)
    native=root/"upstream/lightrag-edp"
    init(native)
    src=native/"fixed-pkg/lightrag"
    write(src,"docker/Dockerfile","FROM test\nRUN bun install \\\n    && bun run build\n")
    write(src,"docker/docker-compose.yml",NATIVE_COMPOSE)
    write(src,"deploy/env.example","HOST=0.0.0.0\n")
    original=write(src,"lightrag/api/server.py","original\n")
    pin=commit(native)
    monkeypatch.setattr(module,"PIN",pin)
    write(root,"patches/0001.patch",
        "diff --git a/fixed-pkg/lightrag/lightrag/api/server.py b/fixed-pkg/lightrag/lightrag/api/server.py\n"
        "--- a/fixed-pkg/lightrag/lightrag/api/server.py\n+++ b/fixed-pkg/lightrag/lightrag/api/server.py\n"
        "@@ -1 +1 @@\n-original\n+patched\n")
    for name in ("unstruct_to_onto/__init__.py","licenses/LICENSE","examples/device.ttl",
        "requirements-ontology.txt","THIRD_PARTY_NOTICES.md","scripts/smoke-live.py"):
        write(root,name,"fixture\n")
    shutil.copytree(ROOT/"deploy",root/"deploy")
    rev=commit(root)
    # Local changes and secrets must not be packaged.
    write(root,".env","API_KEY=local_secret\n")
    write(root,"data/private.txt","private\n")
    write(root,"unstruct_to_onto/__init__.py","local change\n")
    original.write_text("native local change\n")
    return root,src,rev,pin


def test_real_git_archive_patch_and_bundle(project,tmp_path):
    root,src,rev,pin=project
    dest=tmp_path/"staged"
    meta=module.stage(root,dest,"amd64")
    assert meta["revision"]==rev and meta["lightrag_revision"]==pin
    assert meta["image"]==f"unstruct-to-onto:{rev[:12]}-amd64"
    assert meta["platform"]=="linux/amd64"
    native=dest/"native/fixed-pkg/lightrag"
    assert (native/"lightrag/api/server.py").read_text()=="patched\n"
    assert (src/"lightrag/api/server.py").read_text()=="native local change\n"
    assert "bun run tsc --noEmit" in (native/"docker/Dockerfile").read_text()
    assert (dest/"overlay/unstruct_to_onto/__init__.py").read_text()=="fixture\n"
    assert not list(dest.rglob(".env"))
    assert not list(dest.rglob("private.txt"))
    bundle=dest/"bundle"
    compose=(bundle/"compose.yaml").read_text()
    assert meta["image"] in compose and "pull_policy: never" in compose
    assert "build:" not in compose and "./.env:/app/.env" not in compose
    assert "env_file:" in compose and "${BIND_HOST:-127.0.0.1}" in compose
    assert "./data/rag_storage:/app/data/rag_storage" in compose
    assert json.loads((bundle/"build-info.json").read_text())==meta
    with pytest.raises(FileExistsError):module.stage(root,dest,"amd64")


def test_bad_pin_and_native_compose_fail_closed(project,tmp_path,monkeypatch):
    root,_,_,_=project
    monkeypatch.setattr(module,"PIN","0"*40)
    with pytest.raises(RuntimeError,match="pinned"):
        module.stage(root,tmp_path/"bad","arm64")
    with pytest.raises(RuntimeError,match="declaration changed"):
        module.compose_from_native(NATIVE_COMPOSE.replace("context: .","context: other"),"test:1")


def test_bad_patch_refuses_staging(project,tmp_path):
    root,_,_,_=project
    p=root/"patches/0001.patch"
    p.write_text(p.read_text().replace("-original","-wrong"))
    commit(root)
    with pytest.raises(subprocess.CalledProcessError):
        module.stage(root,tmp_path/"bad-patch","amd64")
    assert not (tmp_path/"bad-patch/bundle").exists()


def test_deployment_shell_syntax_and_missing_config(tmp_path):
    for path in ("scripts/build-offline.sh","deploy/deploy-offline.sh"):
        subprocess.run(["bash","-n",str(ROOT/path)],check=True)
    shutil.copy2(ROOT/"deploy/deploy-offline.sh",tmp_path/"deploy-offline.sh")
    (tmp_path/"image.tar").write_text("fixture")
    result=subprocess.check_output(["sha256sum","image.tar"],cwd=tmp_path)
    (tmp_path/"SHA256SUMS").write_bytes(result)
    run=subprocess.run(["bash","deploy-offline.sh"],cwd=tmp_path,capture_output=True,text=True)
    assert run.returncode!=0 and "configure real model endpoints" in run.stderr
    (tmp_path/"image.tar").write_text("corrupted")
    run=subprocess.run(["bash","deploy-offline.sh"],cwd=tmp_path,capture_output=True,text=True)
    assert run.returncode!=0 and "FAILED" in run.stdout


def test_image_uses_native_runtime_and_network_disabled_gate():
    script=(ROOT/"scripts/build-offline.sh").read_text()
    dockerfile=(ROOT/"deploy/Dockerfile.ontology").read_text()
    deploy=(ROOT/"deploy/deploy-offline.sh").read_text()
    assert "docker/Dockerfile" in script and "--network none --user 1000:1000" in script
    assert "pip check" in dockerfile and "native-constraints.txt" in dockerfile
    assert "lightrag.tools.download_cache" in dockerfile
    assert "--no-build --pull never" in deploy and "docker load -i image.tar" in deploy
    assert "image-id.txt" in deploy and "Bundle architecture mismatch" in deploy
