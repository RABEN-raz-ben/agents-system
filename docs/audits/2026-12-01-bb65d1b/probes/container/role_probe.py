"""Normal private API access using ephemeral single-owner role keys, no external transport."""
import json
import secrets
from tempfile import TemporaryDirectory
from fastapi.testclient import TestClient
from backend.app import create_app

with TemporaryDirectory() as data:
    roles = {k: secrets.token_urlsafe(40) for k in ("ADMIN_TOKEN", "OPERATOR_TOKEN", "VIEWER_TOKEN")}
    app = create_app(dict(roles, DATA_DIR=data, MODEL_PROVIDER="mock", RELAY_AUTOMATIONS_DISABLED="1"))
    def headers(role):
        return {"Authorization": "Bearer " + roles[role + "_TOKEN"]}
    with TestClient(app) as client:
        projects = ["audit-blue", "audit-green"]
        for project in projects:
            response = client.post("/api/projects", headers=headers("ADMIN"), json={"id": project, "title": project})
            assert response.status_code == 201
            response = client.post("/api/projects/" + project + "/conversations", headers=headers("ADMIN"), json={"title": project})
            assert response.status_code == 201
        operator_reads = [client.get("/api/projects/" + p, headers=headers("OPERATOR")).status_code for p in projects]
        viewer_reads = [client.get("/api/projects/" + p, headers=headers("VIEWER")).status_code for p in projects]
        unauthenticated = client.get("/api/projects/" + projects[0]).status_code
        assert operator_reads == [200,200] and viewer_reads == [403,403] and unauthenticated == 401
        print(json.dumps({"projects": 2, "operator": operator_reads, "viewer": viewer_reads, "anonymous": unauthenticated}))
