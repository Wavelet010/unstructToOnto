"""Native resource prefixes: apply the integration patch to the pinned archive."""
import ast
import subprocess
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from fastapi import FastAPI, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "lightrag-edp-47f67ae9dd9c20542e4fb772cf8779b953c25c3a.zip"
SERVER = "fixed-pkg/lightrag/lightrag/api/lightrag_server.py"
CHAT = "fixed-pkg/lightrag/lightrag_webui/src/components/retrieval/ChatMessage.tsx"
PREFIX = "/api/v1/knowledge-import/remote"


class IntegrationTests(unittest.TestCase):
    def test_native_swagger_and_document_asset_prefixes(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            with ZipFile(ARCHIVE) as archive:
                for path in (SERVER, CHAT):
                    destination = target / path
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    destination.write_bytes(archive.read(ARCHIVE.stem + "/" + path))
            subprocess.run(["git", "apply", "--check", str(ROOT / "patches/0029-native-resource-prefix.patch")],
                           cwd=target, check=True)
            subprocess.run(["git", "apply", str(ROOT / "patches/0029-native-resource-prefix.patch")],
                           cwd=target, check=True)
            tree = ast.parse((target / SERVER).read_text(encoding="utf-8"))
            endpoint = next(node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)
                            and node.name == "custom_swagger_ui_html")
            endpoint.decorator_list = []
            code = compile(ast.Module(body=[endpoint], type_ignores=[]), SERVER, "exec")
            for prefix in ("", PREFIX):
                app = FastAPI(root_path=prefix, docs_url=None)
                environment = {"app": app, "Request": Request, "HTMLResponse": HTMLResponse,
                               "get_swagger_ui_html": get_swagger_ui_html,
                               "_inject_swagger_theme": lambda html, theme: html}
                exec(code, environment)
                app.add_api_route("/docs", environment["custom_swagger_ui_html"], methods=["GET"])
                with TestClient(app) as client:
                    response = client.get("/docs")
                    self.assertEqual(response.status_code, 200)
                    for uri in ("/openapi.json", "/docs/oauth2-redirect",
                                "/static/swagger-ui/swagger-ui-bundle.js",
                                "/static/swagger-ui/swagger-ui.css", "/static/swagger-ui/favicon-32x32.png"):
                        self.assertIn(prefix + uri, response.text)
            chat = (target / CHAT).read_text(encoding="utf-8")
            self.assertIn("url.startsWith('/assets/') ? backendBaseUrl + url : url", chat)
            self.assertEqual(chat.count("urlTransform={documentAssetUrl}"), 2)
            self.assertIn("defaultUrlTransform(", chat)


if __name__ == "__main__":
    unittest.main()
