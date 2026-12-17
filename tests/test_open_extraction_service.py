"""Contract checks against the patched pinned native source, without models."""
import ast
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

ROOT = Path(os.environ.get(
    "NATIVE_SOURCE_ROOT",
    Path(__file__).resolve().parents[1] / "upstream/lightrag-edp/fixed-pkg/lightrag",
))


def execute_nodes(nodes, namespace):
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "<native>", "exec"), namespace)


class OpenExtractionTests(unittest.TestCase):
    def setUp(self):
        if not (ROOT / "lightrag/api/config.py").is_file():
            self.skipTest("requires the pinned LightRAG checkout with patches applied")

    def test_open_dependencies_accept_missing_and_stale_credentials(self):
        src = ast.parse((ROOT / "lightrag/api/utils_api.py").read_text(encoding="utf-8"))
        names = {"get_combined_auth_dependency", "get_auth_status_dependency"}
        ns = {"Optional": Optional, "auth_configured": False}
        execute_nodes([n for n in src.body if isinstance(n, ast.FunctionDef) and n.name in names], ns)
        app = FastAPI()
        @app.get("/documents", dependencies=[Depends(ns["get_combined_auth_dependency"]())])
        def documents():
            return {"documents": []}
        @app.get("/health")
        def health(open_access=Depends(ns["get_auth_status_dependency"]())):
            return {"open": open_access}
        with TestClient(app) as client:
            for headers in ({}, {"Authorization": "Bearer expired-token", "X-API-Key": "old-key"}):
                self.assertEqual(client.get("/documents", headers=headers).status_code, 200)
                self.assertEqual(client.get("/health", headers=headers).json(), {"open": True})
            schema = client.get("/openapi.json").json()
            self.assertNotIn("securitySchemes", schema.get("components", {}))

    def test_native_status_and_compatibility_login_do_not_request_credentials(self):
        source = ast.parse((ROOT / "lightrag/api/lightrag_server.py").read_text(encoding="utf-8"))
        routes = {n.name: n for n in ast.walk(source) if isinstance(n, ast.AsyncFunctionDef)
                  and n.name in {"get_auth_status", "login"}}
        app = FastAPI()
        ns = dict(app=app, auth_handler=SimpleNamespace(create_token=lambda **_: "guest-token"),
                  core_version="core", api_version_display="api", webui_title=None,
                  webui_description=None)
        execute_nodes([routes["get_auth_status"], routes["login"]], ns)
        with TestClient(app) as client:
            status = client.get("/auth-status").json()
            self.assertFalse(status["auth_configured"])
            self.assertEqual(status["auth_mode"], "disabled")
            self.assertEqual(status["access_token"], "guest-token")
            response = client.post("/login")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), status)
            self.assertNotIn("/login", client.get("/openapi.json").json()["paths"])

    def test_no_account_or_key_can_be_reintroduced_by_legacy_config(self):
        source = ast.parse((ROOT / "lightrag/api/config.py").read_text(encoding="utf-8"))
        init = next(n for n in source.body if isinstance(n, ast.FunctionDef)
                    and n.name == "initialize_config")
        ns = {"argparse": __import__("argparse"), "_initialized": False, "_global_args": None,
              "validate_auth_configuration": lambda _: None,
              "validate_bedrock_auth_configuration": lambda _: None}
        execute_nodes([init], ns)
        args = SimpleNamespace(auth_accounts="old:user", key="old-key")
        result = ns["initialize_config"](args)
        self.assertEqual(result.auth_accounts, "")
        self.assertIsNone(result.key)

    def test_router_has_no_credential_page_or_auth_gate(self):
        ui = ROOT / "lightrag_webui/src"
        router = (ui / "AppRouter.tsx").read_text(encoding="utf-8")
        api = (ui / "api/lightrag.ts").read_text(encoding="utf-8")
        self.assertFalse((ui / "features/LoginPage.tsx").exists())
        self.assertIn('path="/login" element={<Navigate to="/" replace />}', router)
        self.assertIn('path="/*" element={<App />}', router)
        self.assertNotIn("isAuthenticated", router)
        self.assertNotIn("loginToServer", api)
        self.assertNotIn("navigateToLogin()", api)


if __name__ == "__main__":
    unittest.main()
