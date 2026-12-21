import subprocess
import sys
from pathlib import Path
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "apply-lightrag-patches.py"


def git(repo,*args):
    return subprocess.check_output(["git","-C",str(repo),*args],text=True).strip()


@pytest.fixture
def chain(tmp_path):
    repo=tmp_path/"repo"
    repo.mkdir()
    git(repo,"init","-q")
    git(repo,"config","user.name","Test")
    git(repo,"config","user.email","test@example.invalid")
    (repo/"base.txt").write_text("base\n")
    git(repo,"add",".")
    git(repo,"commit","-qm","base")
    pin=git(repo,"rev-parse","HEAD")
    p1=tmp_path/"1.patch"
    p1.write_text("diff --git a/panel.tsx b/panel.tsx\nnew file mode 100644\n--- /dev/null\n+++ b/panel.tsx\n@@ -0,0 +1 @@\n+original panel\n")
    p2=tmp_path/"2.patch"
    p2.write_text("diff --git a/panel.tsx b/panel.tsx\n--- a/panel.tsx\n+++ b/panel.tsx\n@@ -1 +1 @@\n-original panel\n+extended panel\n")
    return repo,pin,p1,p2


def run(chain,*patches):
    repo,pin,_,_=chain
    return subprocess.run([sys.executable,str(SCRIPT),str(repo),pin,*map(str,patches)],capture_output=True,text=True)


def test_clean_and_repeated_apply(chain):
    repo,pin,p1,p2=chain
    assert run(chain,p1,p2).returncode==0
    assert (repo/"panel.tsx").read_text()=="extended panel\n"
    assert run(chain,p1,p2).returncode==0
    assert git(repo,"rev-parse","HEAD")==pin


def test_incremental_apply_preserves_unrelated_edits(chain):
    repo,_,p1,p2=chain
    assert run(chain,p1).returncode==0
    (repo/"base.txt").write_text("unrelated local edit\n")
    assert run(chain,p1,p2).returncode==0
    assert (repo/"base.txt").read_text()=="unrelated local edit\n"
    assert (repo/"panel.tsx").read_text()=="extended panel\n"


def test_refuses_edits_to_patched_file(chain):
    repo,_,p1,p2=chain
    assert run(chain,p1).returncode==0
    (repo/"panel.tsx").write_text("user modification\n")
    result=run(chain,p1,p2)
    assert result.returncode!=0
    assert "local edits" in result.stderr
    assert (repo/"panel.tsx").read_text()=="user modification\n"


def test_real_review_ui_patch_chain(tmp_path):
    # Apply actual new-file/revision hunks to a temporary Git repo, independent
    # of the private LightRAG checkout. Existing original-file hunks in 0002
    # still require the pinned upstream checkout.
    root=SCRIPT.parents[1]
    repo=tmp_path/"ui"
    repo.mkdir()
    git(repo,"init","-q")
    selected=[]
    for name in ("0002-review-ui.patch","0003-extraction-ui.patch","0004-fusion-ui.patch",
                 "0005-catalog-ui.patch","0006-profile-ui.patch","0007-jobs-ui.patch","0008-upload-plan.patch","0009-ontology-graph.patch","0012-review-reset.patch","0013-manual-chunks-ui.patch","0014-p0-usability.patch","0015-p1-workbench.patch","0016-p2-quality.patch","0017-document-chunk-workflow.patch"):
        content=(root/"patches"/name).read_text(encoding="utf-8")
        blocks=["diff --git "+s for s in content.split("diff --git ")[1:]]
        only=[b for b in blocks if "/components/documents/Ontology" in b.splitlines()[0] or "/features/OntologyStudio.tsx" in b.splitlines()[0] or "/utils/ontologyErrors.ts" in b.splitlines()[0]]
        assert only
        part=tmp_path/name
        part.write_text("".join(only),encoding="utf-8")
        git(repo,"apply","--check",str(part))
        git(repo,"apply",str(part))
        selected.extend(only)
    directory=repo/"fixed-pkg/lightrag/lightrag_webui/src/components/documents"
    parent=(directory/"OntologyReviewDialog.tsx").read_text()
    fusion=(directory/"OntologyFusionPanel.tsx").read_text()
    assert "OntologyExtractionPanel" in parent and "OntologyFusionPanel" in parent
    assert "PaginationControls" in fusion and "expected_snapshot_id" in fusion
    assert (directory/"OntologyExtractionPanel.tsx").exists()
    assert "OntologyScopeEditor" in parent
    assert "validAttributes" in fusion
    assert (directory/"OntologyCatalogDialog.tsx").exists()
    assert "OntologyScopeEditor" in (directory/"OntologyProfileDialog.tsx").read_text()

    assert "OntologyJobPanel" in parent
    assert (directory/"OntologyJobPanel.tsx").exists()

    assert (directory/"OntologyUploadSelector.tsx").exists()
    assert (directory/"OntologyUploadStatusDialog.tsx").exists()

    assert "查看本体图谱" in fusion and "onOpenGraph" in parent

    assert "重置并重新匹配" in parent and "act('reset')" in parent

    assert "OntologyChunkEditPanel" in parent and "layoutRevision" in parent
    assert "Array.from" in (directory/"OntologyChunkEditPanel.tsx").read_text()
    assert "batch-action" in parent and "confirm-auto" in parent and "onCompleted" in parent
    assert "allow_partial" in (directory/"OntologyExtractionPanel.tsx").read_text()
    assert "equivalent_uris" in (directory/"OntologyScopeEditor.tsx").read_text(encoding="utf-8")
    assert "accepts(" in (directory/"OntologyScopeEditor.tsx").read_text(encoding="utf-8")
    assert "HighlightedSource" in parent and "onHighlightSpans" in parent
    assert "trial-draft" in (directory/"OntologyProfileDialog.tsx").read_text(encoding="utf-8")
    assert "identity-rules" in fusion
    assert (repo/"fixed-pkg/lightrag/lightrag_webui/src/features/OntologyStudio.tsx").exists()
    assert (repo/"fixed-pkg/lightrag/lightrag_webui/src/utils/ontologyErrors.ts").exists()
    assert "migrate-draft" in (directory/"OntologyProfileDialog.tsx").read_text(encoding="utf-8")
    assert "clone_from_review_id" in parent and "use_heading_context" in parent

    assert "OntologyDocumentLayoutPanel" in parent and "extract-queue" in parent and "chunk-progress" in parent
    assert "source-range" in (directory/"OntologyDocumentLayoutPanel.tsx").read_text(encoding="utf-8")


    # The legacy chain remains reproducible; apply the new workbench as a
    # suffix so existing deployments never need to rewrite historical patches.
    patch=root/"patches"/"0019-simplified-workbench.patch"
    git(repo,"apply","--check",str(patch))
    git(repo,"apply",str(patch))
    parent=(directory/"OntologyReviewDialog.tsx").read_text(encoding="utf-8")
    assert "匹配本体子集" in parent and "预设匹配" in parent
    assert "更多分块操作" not in parent and "OntologyChunkEditPanel" not in parent
    assert "一键确认全部自动建议" not in parent and "批量跳过" not in parent
    assert "validAttributes" in parent and "validRelation" in parent
    assert "replace_existing:true" in parent
    assert "onClick={()=>{if(!busy)focusRow(r)}}" in parent
    assert "finally" in parent and "extract-queue" in parent


    # Apply the two latest UI-only suffixes; the native DocumentManager hunks
    # are checked by the full upstream build.
    note_patch=root/"patches"/"0020-remove-evidence-offset-note.patch"
    git(repo,"apply","--check",str(note_patch))
    git(repo,"apply",str(note_patch))
    assert "证据区间以解析后文本块为基准" not in (directory/"OntologyExtractionPanel.tsx").read_text(encoding="utf-8")

    content=(root/"patches"/"0021-profile-default-selection.patch").read_text(encoding="utf-8")
    blocks=["diff --git "+s for s in content.split("diff --git ")[1:]]
    selected=[b for b in blocks if "/components/documents/Ontology" in b.splitlines()[0]]
    part=tmp_path/"0021-profile-default-selection.patch"
    part.write_text("".join(selected),encoding="utf-8")
    git(repo,"apply","--check",str(part))
    git(repo,"apply",str(part))
    scope=(directory/"OntologyScopeEditor.tsx").read_text(encoding="utf-8")
    profile=(directory/"OntologyProfileDialog.tsx").read_text(encoding="utf-8")
    assert "autoSelectMembers?validAttributes(schema,c).map(a=>a.uri):[]" in scope
    assert "selected&&!validRelation(schema,r,previousClasses)" in scope
    assert "s.relations.includes(r.uri)" in scope
    assert "disabled={busy} autoSelectMembers/>" in profile
    manager=next(b for b in blocks if "/features/DocumentManager.tsx" in b.splitlines()[0])
    assert "-import OntologyUploadStatusDialog" in manager
    assert "-            <OntologyUploadStatusDialog" in manager
    assert not any(line.startswith("+") and "jumpReviewTarget" in line for line in manager.splitlines())


    partial_patch=root/"patches"/"0022-partial-extraction-results.patch"
    git(repo,"apply","--check",str(partial_patch))
    git(repo,"apply",str(partial_patch))
    extraction=(directory/"OntologyExtractionPanel.tsx").read_text(encoding="utf-8")
    fusion=(directory/"OntologyFusionPanel.tsx").read_text(encoding="utf-8")
    assert "部分成功" in extraction and "result.diagnostics" in extraction
    assert "预览当前可用结果" in fusion and "allow_partial:!result.complete" in fusion
    assert "p.phase==='partial'?'部分成功'" in (directory/"OntologyReviewDialog.tsx").read_text(encoding="utf-8")

    assert "下载 JSON（LightRAG 2.0）" in fusion and "download('native')" in fusion

    assert "a.download=format==='json'?'lightrag-graph.json'" in fusion

    tolerant_patch=root/"patches"/"0023-tolerant-review-reextract.patch"
    git(repo,"apply","--check",str(tolerant_patch))
    git(repo,"apply",str(tolerant_patch))
    parent=(directory/"OntologyReviewDialog.tsx").read_text(encoding="utf-8")
    extraction=(directory/"OntologyExtractionPanel.tsx").read_text(encoding="utf-8")
    assert "仍有未匹配的文本块，请选择抽取范围后再应用" not in parent
    assert "rows=rows.filter(canQueue)" in parent
    assert "补充抽取当前块" in extraction and "覆盖抽取当前块" in extraction
    assert "evidenceSpans" in extraction and "evidence.fragments" in extraction

    whole_patch=root/"patches"/"0024-whole-document-export-classes.patch"
    git(repo,"apply","--check",str(whole_patch))
    git(repo,"apply",str(whole_patch))
    parent=(directory/"OntologyReviewDialog.tsx").read_text(encoding="utf-8")
    fusion=(directory/"OntologyFusionPanel.tsx").read_text(encoding="utf-8")
    assert "1. 整文抽取" in parent and "整文统一抽取范围" in parent
    assert "fixed_profile:mode==='full'?wholePreset:null" in parent
    assert "抽取整文（全部文本块）" in parent
    assert "/extracted-classes" in fusion and "selected_classes:" in fusion
    assert "filter(cls=>visible(schema.ontology_id,cls.uri))" in fusion

    direct_patch=root/"patches"/"0025-direct-full-export.patch"
    git(repo,"apply","--check",str(direct_patch))
    git(repo,"apply",str(direct_patch))
    fusion=(directory/"OntologyFusionPanel.tsx").read_text(encoding="utf-8")
    assert "全量导出（LightRAG 2.0）" in fusion
    assert "download('json',true)" in fusion
    assert "all?{identity_rules:[],selected_classes:null,allow_partial:true}" in fusion
    assert "if(!all&&!result)return" in fusion
    assert "download('json')" in fusion and "expected_snapshot_id:result!.snapshot_id" in fusion

    content=(root/"patches"/"0026-document-graph-sources.patch").read_text(encoding="utf-8")
    blocks=["diff --git "+s for s in content.split("diff --git ")[1:]]
    selected=[b for b in blocks if "/components/documents/Ontology" in b.splitlines()[0]]
    part=tmp_path/"0026-document-graph-sources.patch"
    part.write_text("".join(selected),encoding="utf-8")
    git(repo,"apply","--check",str(part))
    git(repo,"apply",str(part))
    parent=(directory/"OntologyReviewDialog.tsx").read_text(encoding="utf-8")
    assert "提取全部失败" in parent and "提取全部未提取" in parent
    assert "extraction_override:true" in parent and "切换预设/范围" in parent
    graph=next(b for b in blocks if "/features/GraphViewer.tsx" in b.splitlines()[0])
    assert "全部文档导出（2.0）" in graph and "/ontology/graph-sources/global/export" in graph
    native=next(b for b in blocks if "lightrag/lightrag.py" in b.splitlines()[0])
    assert native.count("+                await purge_missing_document") >= 1

    content=(root/"patches"/"0027-export-property-names.patch").read_text(encoding="utf-8")
    blocks=["diff --git "+s for s in content.split("diff --git ")[1:]]
    selected=[b for b in blocks if "/components/documents/Ontology" in b.splitlines()[0]]
    part=tmp_path/"0027-export-property-names.patch"
    part.write_text("".join(selected),encoding="utf-8")
    git(repo,"apply","--check",str(part))
    git(repo,"apply",str(part))
    fusion=(directory/"OntologyFusionPanel.tsx").read_text(encoding="utf-8")
    assert "ontologyDownload(path+'/export?format='+format" in fusion
    assert "a.download=" not in fusion
    assert "filename*=UTF-8" in content or "filename\\*=UTF-8" in content
    assert "global/export?export_date=" in content and '"Content-Disposition"' in content


def test_graph_attribute_ui_patch_applies_to_original_properties_view(tmp_path):
    """Verify both PropertiesView patches against the checked-in upstream source."""
    from zipfile import ZipFile
    root=SCRIPT.parents[1]
    archive=root/"lightrag-edp-47f67ae9dd9c20542e4fb772cf8779b953c25c3a.zip"
    repo=tmp_path/"graph-ui"
    repo.mkdir()
    git(repo,"init","-q")
    view="fixed-pkg/lightrag/lightrag_webui/src/components/graph/PropertiesView.tsx"
    path=repo/view
    path.parent.mkdir(parents=True)
    with ZipFile(archive) as z:
        path.write_bytes(z.read(archive.stem+"/"+view))
    original=(root/"patches"/"0009-ontology-graph.patch").read_text(encoding="utf-8")
    blocks=["diff --git "+s for s in original.split("diff --git ")[1:]]
    part=tmp_path/"original-graph-view.patch"
    part.write_text("".join(b for b in blocks if view in b.splitlines()[0]),encoding="utf-8")
    git(repo,"apply",str(part))
    patch=root/"patches"/"0028-node-extracted-properties.patch"
    git(repo,"apply","--check",str(patch))
    git(repo,"apply",str(patch))
    contents=path.read_text(encoding="utf-8")
    assert "<OntologyNodeAttributes attributes={attributes} />" in contents
    assert "if (!readOnly && focusedNode)" in contents and "else if (selectedNode)" in contents
    assert "(readOnly && name === 'attributes')" in contents
    assert (path.parent/"OntologyNodeAttributes.test.tsx").exists()
