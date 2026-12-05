import asyncio
import os
import sqlite3
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import asdict, replace
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from agents import AgentRegistry
from automation.actions import AutomationActions
from automation.lab_intents import LabOutbox
from automation.lab_reviews import read_reviews
from automation.dynamic_reviews import read_dynamic
from automation.runner import AutomationRunner
from automation.state import AutomationError, AutomationStore, utc_now
from automation.webhooks import router as automation_webhooks
from backend.automations import controls as automation_controls, router as automation_api
from backend.build_info import source_checkout
from backend.conversation_runs import ConversationRuns
from backend.conversations import router as conversations
from backend.runtime_policy import LocalRuntimePolicies
from backend.engineering import router as engineering_api
from backend.extensions import extension_catalog
from backend.history import router as history
from backend.project_insights import router as project_insights
from backend.integrations import router as integrations_api
from backend.knowledge import router as knowledge
from backend.project_memory import router as project_memory
from backend.runtime import AUTOMATION_RESTORE_HOLD, InstanceLock
from backend.schemas import Followup, Job, Project
from backend.skill_service import SkillService
from backend.skills import router as skill_api
from backend.workflow_reuse import router as workflow_reuse
from tools.skills import SkillConflict
from execution.client import BrokerClient
from execution.protocol import ExecutionError
from integrations.recipes import router as recipes
from integrations.research_plan import ResearchLimits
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
from orchestration.strength import STRENGTH_CAPS
from scripts.config import ROOT, load_env
from security.ingress import Access, Ingress, administrator, writer
from security.integration_vault import Vault
from strategy_contract import DynamicStrategy
from tools.registry import ToolRegistry


def create_app(env=None, *, integration_transport=None, integration_providers=None, mac_login_path=None):
    if env is None:
        if mac_login_path is None and sys.platform == "darwin":
            mac_login_path = ROOT / ".env.mac-login.sqlite3"
        load_env()
        env = os.environ
    access = Access(env)
    from relay_cluster.db import Database
    from relay_cluster.peer import peer_config
    shared_config = peer_config(env)
    cluster_database = Database.from_env(env)
    data = Path(env.get("DATA_DIR", ".data")).resolve()
    gateway = Gateway.from_env(env)
    if env.get("RELAY_COMPOSE") == "1" and env.get("RELAY_COMPOSE_LOCAL_ONLY") == "1":
        model_settings = gateway.settings
        if (model_settings.provider != "local" or model_settings.fallback
                or any(provider != "local" for provider in model_settings.routes.values())):
            raise ValueError("Local Compose profile requires local-only model routing without fallback")
    socket_path = env.get("RELAY_EXECUTION_SOCKET")
    broker = BrokerClient(socket_path) if socket_path else None
    automation_setting = env.get("RELAY_AUTOMATIONS_DISABLED", "0")
    if automation_setting not in {"0", "1"}:
        raise ValueError("RELAY_AUTOMATIONS_DISABLED must be 0 or 1")
    automation_disabled = automation_setting == "1"
    lab_path = env.get("RELAY_LAB_OUTBOX")
    review_file = env.get("RELAY_LAB_REVIEW_FILE")
    evaluation_file = env.get("RELAY_DYNAMIC_EVAL_FILE")
    if review_file and not Path(review_file).is_absolute():
        raise ValueError("Use an absolute lab review file path")
    limits = EngineLimits(
        max_workers=STRENGTH_CAPS["strong"],
        max_active=int(env.get("TASK_ACTIVE", 2)),
        max_queued=int(env.get("TASK_QUEUED", 8)),
        max_tokens=int(env.get("TASK_TOKENS", 24000)),
        timeout_seconds=float(env.get("TASK_TIMEOUT_SECONDS", 90)),
    )

    chat_limits = replace(limits, max_depth=4)
    dynamic_strategy = DynamicStrategy.from_env(env)
    research_limits = ResearchLimits.from_env(env)

    @asynccontextmanager
    async def local_lifespan(app):
        with InstanceLock(data):
            store = Store(data / "workbench.sqlite3")
            try:
                tools = ToolRegistry(store, data / "workspace")
                registry = AgentRegistry.load(env.get("WORKBENCH_AGENT_PROFILES"))
                capacity = JobCapacity(limits)
                engine = Engine(store, gateway, tools, limits=limits, registry=registry, capacity=capacity)
                engineering = None
                repository = None
                application = None
                if broker is not None:
                    from orchestration.application import ApplicationEngineer
                    from orchestration.engineering import EngineeringRun
                    from orchestration.repository_agent import RepositoryAgent
                    application = ApplicationEngineer(broker, gateway, registry)
                    engineering = EngineeringRun(broker, gateway, registry)
                    repository = RepositoryAgent(broker, gateway, registry)
                app.state.execution_broker = broker
                app.state.integrations = IntegrationService(store, Vault(data / "integration-credentials"),
                                                            gateway, broker, transport=integration_transport,
                                                            providers=integration_providers, research_limits=research_limits)
                app.state.integrations.state.recover()
                app.state.memory = MemoryService(store, env, broker)
                app.state.skills = SkillService(store)
                app.state.conversation_runs = ConversationRuns(
                    store, AdaptiveRun(registry, gateway, tools, chat_limits, strategy=dynamic_strategy),
                    chat_limits, capacity=capacity,
                    engineering=engineering, repository=repository, application=application, memory=app.state.memory,
                    skills=app.state.skills, integrations=app.state.integrations,
                    runtime_policies=LocalRuntimePolicies(cluster_database, ROOT) if cluster_database else None)
                app.state.automation_disabled = automation_disabled
                app.state.automation_store = AutomationStore(store)
                restore_hold = data / AUTOMATION_RESTORE_HOLD
                if os.path.lexists(restore_hold):
                    app.state.automation_store.set_global(False, "restore", utc_now())
                    restore_hold.unlink()
                elif app.state.automation_store.global_enabled():
                    if automation_disabled:
                        app.state.automation_store.set_global(False, "runtime", utc_now())
                    elif not app.state.automation_store.has_dispatch_authorization():
                        app.state.automation_store.set_global(False, "upgrade", utc_now())
                app.state.automation_webhook_vault = Vault(data / "automation-webhooks")
                app.state.automation_actions = AutomationActions(
                    store, app.state.integrations, app.state.conversation_runs, gateway, broker, capacity,
                    LabOutbox(lab_path) if lab_path else None, skills=app.state.skills)
                app.state.automations = AutomationRunner(app.state.automation_store, app.state.automation_actions.execute)
                app.state.progress_streams = set()
                app.state.engine, app.state.store, app.state.tools = (
                    engine,
                    store,
                    tools,
                )
                async with AsyncExitStack() as lifetime:
                    lifetime.push_async_callback(app.state.integrations.close)
                    await engine.start()
                    lifetime.push_async_callback(engine.close)
                    await app.state.conversation_runs.start()
                    lifetime.push_async_callback(app.state.conversation_runs.close)
                    await app.state.automations.start()
                    lifetime.push_async_callback(app.state.automations.close)
                    if shared_config:
                        from relay_cluster.peer import Peer

                        peer = Peer(data / "shared-coordinator", shared_config, env)
                        app.state.cluster_peer = peer
                        supervision = asyncio.create_task(peer.supervise())

                        async def stop_peer():
                            supervision.cancel()
                            await asyncio.gather(supervision, return_exceptions=True)
                            await run_in_threadpool(peer.close)

                        lifetime.push_async_callback(stop_peer)
                    yield
            finally:
                store.close()

    @asynccontextmanager
    async def lifespan(app):
        try:
            async with local_lifespan(app):
                yield
        finally:
            if cluster_database is not None:
                await run_in_threadpool(cluster_database.close)

    app = FastAPI(
        title="Relay · Personal AI Workbench",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.add_middleware(Ingress, access=access, mac_login_path=mac_login_path, worker_api=cluster_database is not None)
    if cluster_database is not None:
        from backend.cluster import install
        from backend.cluster_members import install as install_members
        install(app, cluster_database)
        install_members(app, cluster_database)
    if shared_config:
        from backend.cluster_peer import install as install_peer
        install_peer(app)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        if getattr(request.scope.get("route"), "path", "").startswith(("/api/cluster/", "/api/cluster-peer/")):
            return JSONResponse({"detail": "Invalid cluster request", "code": "invalid_input"}, 422)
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
    app.add_exception_handler(SkillConflict, handler(409))
    app.add_exception_handler(EngineBusy, handler(429, "Task queue is full"))
    app.add_exception_handler(EngineUnavailable, handler(503, "Scheduler unavailable"))
    app.add_exception_handler(sqlite3.Error, handler(503, "State database unavailable"))

    @app.exception_handler(AutomationError)
    async def automation_error(request, error):
        status = {"approval_required": 403, "capability_denied": 403, "conflict": 409, "expired": 409,
                  "scope_changed": 409, "disabled": 409, "global_disabled": 409, "paused": 409,
                  "overlap": 409, "duplicate": 409, "limit": 429, "queue_full": 429, "delivery_limit": 429,
                  "broker_unavailable": 503, "lab_unavailable": 503}.get(error.code, 422)
        return JSONResponse({"detail": str(error), "code": error.code}, status)

    @app.exception_handler(ExecutionError)
    async def execution_error(request, error):
        status = {"broker_unavailable": 503, "sandbox_unavailable": 503, "parser_unavailable": 503,
                  "index_timeout": 504, "parser_timeout": 504, "capability_denied": 403,
                  "approval_required": 403, "destination_denied": 403, "conflict": 409,
                  "app_running": 409, "app_stopped": 409, "app_busy": 503, "app_storage": 503,
                  "app_unavailable": 503}.get(error.code, 422)
        return JSONResponse({"detail": str(error), "code": error.code}, status)

    @app.exception_handler(IntegrationError)
    async def integration_error(request, error):
        status = {"disabled": 403, "capability_denied": 403, "destination_denied": 403, "approval_required": 403, "conflict": 409,
                  "invalidated": 409, "busy": 429, "limit": 429, "credential_unavailable": 503}.get(error.code, 422)
        return JSONResponse({"detail": str(error), "code": error.code}, status)

    @app.get("/login-key-limit.js", include_in_schema=False)
    def login_key_limit():
        maximum = max(map(len, access.keys.values()))
        return Response(f"export default {maximum};", media_type="text/javascript")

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
    async def session(request: Request):
        strategies = await broker.strategies() if broker else set()
        await gateway.refresh_hardware()
        return {
            "role": request.state.role,
            "report_build": {"version": app.version, **await run_in_threadpool(source_checkout, ROOT)},
            "models": gateway.describe(),
            "limits": asdict(limits),
            "execution_strength": {"default": "medium", "caps": STRENGTH_CAPS},
            "features": {"conversations": True, "conversation_memory": request.state.role != "viewer",
                         "project_insights": request.state.role != "viewer", "skills": True,
                         "engineering": "engineering" in strategies,
                         "repository": "repository" in strategies, "application": "application" in strategies,
                         "development": "repository" in strategies, "integrations": True,
                         "memory": True, "automations": True, "workspace": True,
                         "lab_reviews": request.state.role == "admin", "lab_dashboard": request.state.role == "admin",
                         "cluster": cluster_database is not None and request.state.role == "admin",
                         "cluster_peer": shared_config is not None and request.state.role == "admin"},
        }

    def review_snapshot():
        if not review_file:
            return None
        try:
            return read_reviews(review_file)
        except FileNotFoundError:
            return None
        except (OSError, ValueError, RecursionError):
            raise HTTPException(503, "Lab review summary unavailable") from None

    @app.get("/api/lab/reviews", dependencies=[Depends(administrator)])
    def lab_reviews():
        snapshot = review_snapshot()
        return {"configured": bool(review_file), "items": snapshot["items"] if snapshot else []}

    @app.get("/api/lab/dashboard", dependencies=[Depends(administrator)])
    def lab_dashboard():
        snapshot = review_snapshot()
        data = {"configured": bool(review_file), "available": snapshot is not None,
                "version": None, "items": [], "experiments": [], "learnings": [], "studies": []}
        return JSONResponse({**data, **(snapshot or {})}, headers={"Cache-Control": "no-store"})

    @app.get("/api/lab/dynamic", dependencies=[Depends(administrator)])
    def lab_dynamic():
        snapshot = None
        if evaluation_file:
            try:
                snapshot = read_dynamic(evaluation_file)
            except FileNotFoundError:
                pass
            except (OSError, ValueError, RecursionError):
                raise HTTPException(503, "Dynamic evaluation summary unavailable") from None
        schedules = app.state.automation_store
        return JSONResponse({"configured": bool(evaluation_file), "runs": snapshot["runs"] if snapshot else [],
                             "strategies": snapshot.get("strategies", []) if snapshot else [],
                             "automation_enabled": schedules.global_enabled(),
                             "schedules": schedules.dynamic_schedule_status()},
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/agents")
    def agents():
        return app.state.engine.registry.describe()

    @app.get("/api/extensions")
    async def extensions():
        return extension_catalog(app.state.tools, strategies=await broker.strategies() if broker else (),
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
            job.prompt, project=job.project, workers=job.workers, strength=job.strength, actor=role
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
            strength=message.strength,
            actor=role,
        )
        return {"id": new_id}

    @app.post("/api/tasks/{task_id}/cancel")
    async def cancel(task_id: str, role: str = Depends(writer)):
        if not await app.state.engine.cancel(task_id, owner="local", actor=role):
            raise HTTPException(409, "Task is already stopping or terminal")
        return {"id": task_id, "status": "cancelled"}

    @app.get("/api/readiness")
    async def readiness(request: Request, components: bool = False):
        queue = await app.state.engine.queue_status()
        runs = await app.state.conversation_runs.queue_status()
        if not queue["ready"] or not runs["ready"]:
            raise HTTPException(503, "Scheduler unavailable")
        for state in ("queued", "running"):
            queue[state] += runs[state]
        result = {"database": "readable", "scheduler": queue}
        if components and env.get("RELAY_COMPOSE") == "1":
            from backend.compose_readiness import model_status, shared_status

            result["compose"] = {
                "model": await model_status(gateway.settings),
                "isolated_execution": "not_started",
                "learning": "not_started",
                "shared": await shared_status(getattr(app.state, "cluster_peer", None), request.state.role),
            }
        return result

    @app.get("/api/metrics")
    def metrics():
        return snapshot()

    app.include_router(project_insights)
    app.include_router(history)
    app.include_router(knowledge)
    app.include_router(project_memory)
    app.include_router(skill_api)
    app.include_router(automation_api)
    app.include_router(workflow_reuse)
    app.include_router(automation_controls)
    app.include_router(automation_webhooks)
    app.include_router(recipes)
    app.include_router(conversations)
    app.include_router(engineering_api)
    app.include_router(integrations_api)
    app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True), name="console")
    return app
