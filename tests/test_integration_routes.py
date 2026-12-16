import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI, Depends, HTTPException, Header
from fastapi.testclient import TestClient
from unstruct_to_onto.integration_routes import create_integration_routes


class IntegrationTests(unittest.TestCase):
    def test_discovery_preserves_native_prefix_and_auth(self):
        def auth(x_api_key: str = Header(default="")):
            if x_api_key != "test-service-key":
                raise HTTPException(401)
        app = FastAPI(root_path="/api/v1/knowledge-import/remote")
        app.include_router(create_integration_routes(SimpleNamespace(workspace="demo")),
                           prefix="/ontology", dependencies=[Depends(auth)])
        client = TestClient(app)
        self.assertEqual(client.get("/ontology/integration").status_code, 401)
        with patch.dict(os.environ, {"UNSTRUCT_TO_ONTO_PROJECT_KEY": "test-project"}):
            result = client.get("/ontology/integration", headers={"X-API-Key":"test-service-key"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), {"protocolVersion":"1", "schemaVersion":"2.0",
            "apiPrefix":"/api/v1/knowledge-import/remote", "projectKey":"test-project", "workspace":"demo"})


if __name__ == "__main__":
    unittest.main()
