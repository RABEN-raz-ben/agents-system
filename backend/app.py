import os
import sqlite3
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import asdict
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from agents import AgentRegistry
from backend.conversation_runs import ConversationRuns
from backend.conversations import router as conversations
from backend.engineering import router as engineering_api
from backend.extensions import extension_catalog
from backend.history import router as history
from backend.integrations import router as integrations_api
from backend.knowledge import router as knowledge
from backend.project_memory import router as project_memory
from backend.runtime import InstanceLock
from backend.schemas import Followup, Job, Project
from execution.client import BrokerClient
from execution.protocol import ExecutionError
from integrations.recipes import router as recipes
from integrations.sdk import IntegrationError
from integrations.service import IntegrationService
from memory.conversations import ConversationConflict
from memory.knowledge import MemoryConflict
from memory.service import MemoryService
from memory.store import Store
from models import Gateway
from monitoring.host import snapshot
from orchestration import Engine, EngineBusy, EngineLimits, EngineUnavailable
from orchestration.adaptive import AdaptiveRun
from orchestration.capacity import JobCapacity
from scripts.config import ROOT, load_env
from security.ingress import Access, Ingress, writer
from security.integration_vault import Vault
from tools.registry import ToolRegistry


def create_app(env=None, *, integration_transport=None, integration_providers=None):
    if env is None:
        load_env()
        env = os.environ
    access = Access(env)
    data = Path(env.get("DATA_DIR", ".data")).resolve()
    gateway = Gateway.from_env(env)
    socket_path = env.get("RELAY_EXECUTION_SOCKET")
    broker = BrokerClient(socket_path) if socket_path else None
    limits = EngineLimits(
        max_active=int(env.get("TASK_ACTIVE", 2)),
        max_queued=int(env.get("TASK_QUEUED", 8)),
        max_tokens=int(env.get("TASK_TOKENS", 24000)),
        timeout_seconds=float(env.get("TASK_TIMEOUT_SECONDS", 90)),
    )

    @asynccontextmanager
    async def lifespan(app):
        with InstanceLock(data):
            store = Store(data / "workbench.sqlite3")
            try:
                tools = ToolRegistry(store, data / "workspace")
                registry = AgentRegistry.load(env.get("WORKBENCH_AGENT_PROFILES"))
                capacity = JobCapacity(limits)
                engine = Engine(store, gateway, tools, limits=limits, registry=registry, capacity=capacity)
                engineering = None
                if broker is not None:
                    from orchestration.engineering import EngineeringRun
                    engineering = EngineeringRun(broker, gateway, registry)
                app.state.execution_broker = broker
                app.state.integrations = IntegrationService(store, Vault(data / "integration-credentials"),
                                                            gateway, broker, transport=integration_transport,
                                                            providers=integration_providers)
                app.state.integrations.state.recover()
                app.state.memory = MemoryService(store, env, broker)
                app.state.conversation_runs = ConversationRuns(
                    store, AdaptiveRun(registry, gateway, tools, limits), limits, capacity=capacity,
                    engineering=engineering, memory=app.state.memory)
                app.state.progress_streams = set()
                app.state.engine, app.state.store, app.state.tools = (
                    engine,
                    store,
                    tools,
                )
                async with AsyncExitStack() as lifetime:
                    await engine.start()
                    lifetime.push_async_callback(engine.close)
                    await app.state.conversation_runs.start()
                    lifetime.push_async_callback(app.state.conversation_runs.close)
                    yield
            finally:
                store.close()

    app = FastAPI(
        title="Relay · Personal AI Workbench",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.add_middleware(Ingress, access=access)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        return JSONResponse(
            {
                "detail": "Invalid request fields",
                "fields": [e["loc"] for e in exc.errors()][:12],
            },
            422,
        )

    def handler(status, detail=None):
        async def respond(request, exc):
            return JSONResponse({"detail": detail or str(exc)}, status)

        return respond

    app.add_exception_handler(ValueError, handler(422))
    app.add_exception_handler(KeyError, handler(404, "Resource unavailable"))
    app.add_exception_handler(PermissionError, handler(403, "Action denied"))
    app.add_exception_handler(FileExistsError, handler(409, "File already exists"))
    app.add_exception_handler(FileNotFoundError, handler(404, "File unavailable"))
    app.add_exception_handler(ConversationConflict, handler(409))
    app.add_exception_handler(MemoryConflict, handler(409))
    app.add_exception_handler(EngineBusy, handler(429, "Task queue is full"))
    app.add_exception_handler(EngineUnavailable, handler(503, "Scheduler unavailable"))
    app.add_exception_handler(sqlite3.Error, handler(503, "State database unavailable"))

    @app.exception_handler(ExecutionError)
    async def execution_error(request, error):
        status = {"broker_unavailable": 503, "sandbox_unavailable": 503, "parser_unavailable": 503,
                  "index_timeout": 504, "parser_timeout": 504, "capability_denied": 403,
                  "approval_required": 403, "destination_denied": 403, "conflict": 409}.get(error.code, 422)
        return JSONResponse({"detail": str(error), "code": error.code}, status)

    @app.exception_handler(IntegrationError)
    async def integration_error(request, error):
        status = {"disabled": 403, "capability_denied": 403, "destination_denied": 403, "conflict": 409,
                  "invalidated": 409, "busy": 429, "limit": 429, "credential_unavailable": 503}.get(error.code, 422)
        return JSONResponse({"detail": str(error), "code": error.code}, status)

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/api/schema", include_in_schema=False)
    def schema():
        spec = app.openapi()
        spec.setdefault("components", {}).setdefault("securitySchemes", {})[
            "roleKey"
        ] = {
            "type": "http",
            "scheme": "bearer",
            "description": "Personal workspace role key",
        }
        spec["security"] = [{"roleKey": []}]
        spec["paths"]["/healthz"]["get"]["security"] = []
        return spec

    @app.get("/api/session")
    def session(request: Request):
        return {
            "role": request.state.role,
            "models": gateway.describe(),
            "limits": asdict(limits),
            "features": {"conversations": True, "engineering": broker is not None, "integrations": True, "memory": True},
        }

    @app.get("/api/agents")
    def agents():
        return app.state.engine.registry.describe()

    @app.get("/api/extensions")
    def extensions():
        return extension_catalog(app.state.tools, engineering=broker is not None,
                                 providers=app.state.integrations.providers.kinds)

    @app.get("/api/tasks")
    def tasks(
        project: Project = "default", limit: int = Query(default=60, ge=1, le=100)
    ):
        return app.state.store.task_summaries(project=project, limit=limit)

    @app.get("/api/tasks/{task_id}")
    def task(task_id: str):
        return app.state.store.task(task_id)

    @app.get("/api/tasks/{task_id}/events")
    def events(task_id: str, after: int = Query(default=0, ge=0)):
        return app.state.store.events(task_id, after=after)

    @app.post("/api/tasks", status_code=202)
    async def submit(job: Job, role: str = Depends(writer)):
        task_id = await app.state.engine.submit(
            job.prompt, project=job.project, workers=job.workers, actor=role
        )
        return {"id": task_id}

    @app.post("/api/tasks/{task_id}/followup", status_code=202)
    async def followup(task_id: str, message: Followup, role: str = Depends(writer)):
        previous = app.state.store.task(task_id)
        if previous["status"] != "completed":
            raise HTTPException(409, "Wait for the previous response")
        new_id = await app.state.engine.submit(
            message.prompt,
            project=previous["project"],
            history_task_id=task_id,
            actor=role,
        )
        return {"id": new_id}

    @app.post("/api/tasks/{task_id}/cancel")
    async def cancel(task_id: str, role: str = Depends(writer)):
        if not await app.state.engine.cancel(task_id, owner="local", actor=role):
            raise HTTPException(409, "Task is already stopping or terminal")
        return {"id": task_id, "status": "cancelled"}

    @app.get("/api/readiness")
    async def readiness():
        queue = await app.state.engine.queue_status()
        runs = await app.state.conversation_runs.queue_status()
        if not queue["ready"] or not runs["ready"]:
            raise HTTPException(503, "Scheduler unavailable")
        for state in ("queued", "running"):
            queue[state] += runs[state]
        return {"database": "readable", "scheduler": queue}

    @app.get("/api/metrics")
    def metrics():
        return snapshot()

    app.include_router(history)
    app.include_router(knowledge)
    app.include_router(project_memory)
    app.include_router(recipes)
    app.include_router(conversations)
    app.include_router(engineering_api)
    app.include_router(integrations_api)
    app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True), name="console")
    return app
