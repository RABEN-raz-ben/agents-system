"""Stateless Vercel entry point. All agent and model work belongs to workers."""

from contextlib import asynccontextmanager
from hmac import compare_digest
import os
from pathlib import Path
import re

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from backend import cluster, cluster_members, control_identity
from relay_cluster.db import ClusterError, Database
from security.ingress import Ingress, administrator


class ControlAccess:
    def __init__(self, key):
        self.key = key

    def identify(self, header):
        prefix, _, key = header.partition(" ")
        if (prefix.lower() == "bearer" and self.key and key.isascii() and len(key) <= 256
                and compare_digest(key, self.key)):
            return "admin"
        return None


def create_control_plane(env):
    # Imports during Vercel's packaging run without a live database. Requests fail
    # closed until valid runtime credentials are installed by the operator.
    key = env.get("RELAY_CONTROL_ADMIN_TOKEN", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", key) or key.startswith("web_"):
        key = ""
    config_error = None
    database = None
    try:
        if env.get("VERCEL") == "1" and env.get("RELAY_CLUSTER_LOCAL_DEV") == "1":
            raise ClusterError("invalid_configuration")
        if not key or not env.get("DATABASE_URL"):
            raise ClusterError("invalid_configuration")
        database = Database(env["DATABASE_URL"], env, serverless=True)
    except ClusterError as error:
        config_error = error.code

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            if database:
                database.close()

    app = FastAPI(title="Relay Control Plane", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.control_plane = True
    cluster.install(app, database)
    if database:
        cluster_members.install(app, database)
        control_identity.install(app, database)
    app.add_middleware(Ingress, access=ControlAccess(key), worker_api=True, hosted=True)

    @app.middleware("http")
    async def unavailable(request, call_next):
        if config_error and request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "Coordinator configuration is unavailable", "code": config_error},
                                status_code=503, headers={"Cache-Control": "no-store"})
        return await call_next(request)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _exception):
        return JSONResponse({"detail": "Invalid coordinator request", "code": "invalid_input"}, status_code=422)

    @app.get("/healthz")
    def health():
        return {"status": "ok", "mode": "control"}

    @app.get("/api/session")
    def session(request: Request):
        role = request.state.role
        if role == "admin":
            return {"mode": "control", "role": "admin", "features": {"cluster": True, "cluster_peer": True}}
        if role == "hosted_member":
            secret = request.headers["authorization"].removeprefix("Bearer ")
            principal = request.app.state.control_identity.authenticate(secret)
            return {"mode": "control", "role": "member", "actor": principal["user_id"],
                    "features": {"cluster": False, "cluster_peer": True}}
        raise HTTPException(401, "A valid browser credential is required")

    @app.get("/api/projects")
    def projects(request: Request):
        administrator(request)
        return [{"id": row["id"], "title": row["id"]} for row in request.app.state.cluster_queue.projects()]

    @app.get("/api/ready")
    def ready(request: Request):
        administrator(request)
        return database.ready()

    @app.get("/login-key-limit.js")
    def login_key_limit():
        return Response("export default 256;", media_type="text/javascript")

    app.mount("/", StaticFiles(directory=Path(__file__).resolve().parents[1] / "frontend", html=True), name="frontend")
    return app


app = create_control_plane(os.environ)
