"""Host-only authorizer for disposable software engineering operations."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import stat
import threading
import time
import uuid

from pydantic import Field, ValidationError

from .dependencies import ApprovedDependencies
from .development_cache import DevelopmentCache
from .source_index import dependencies as inspect_dependencies, search
from .protocol import (
    Candidate, Envelope, ExecutionError, FRAME_LIMIT, MAX_PROJECT_BYTES, Strict, VERSION,
    apply_edits, digest, encode, fingerprint, source_path, source_revision,
)

# Model-generated file edits are applied to a candidate snapshot, never to the managed source.
_WORKSPACE_OPS = frozenset({
    "files.list", "files.read", "files.write", "files.patch", "files.diff", "files.import",
    "code.search", "code.dependencies", "git.prepare", "git.status", "git.diff", "git.branch",
    "git.commit", "git.worktree",
})
_TICKET_TTL = 900


class Verify(Candidate):
    browser: dict
    build_outputs: list[str] = Field(default_factory=list, max_length=8)


class Terminal(Strict):
    argv: list[str] = Field(min_length=1, max_length=8)
    artifacts: list[str] = Field(default_factory=list, max_length=8)
    worktree: str | None = None


class BrowserCommand(Strict):
    check: dict
    worktree: str | None = None


class BrowserSnapshot(Strict):
    files: dict[str, str] = Field(min_length=1, max_length=3)
    check: dict


@contextmanager
def broker_lease(root, *, offline=False):
    """The serving process and embedded dispatches share a fence with cold recovery."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("Broker storage must be private and owner-controlled")
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if offline else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Broker storage is in use by a service or cold recovery") from None
        yield
    finally:
        os.close(fd)


class Broker:
    def __init__(self, root, sandbox, delivery, *, workspace_factory=None, browser=None, dependencies=ApprovedDependencies,
                 development_cache=DevelopmentCache, managed_apps_only=False, repository_catalog=None):
        if managed_apps_only and sandbox is not None:
            raise ValueError("A managed-applications-only broker cannot attach a sandbox")
        self.managed_apps_only = managed_apps_only
        if not managed_apps_only and workspace_factory is None:
            from .workspace import ProjectWorkspace
            workspace_factory = ProjectWorkspace
        if not managed_apps_only and browser is None:
            from .browser import check_browser
            browser = check_browser
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink() or stat.S_IMODE(self.root.stat().st_mode) & 0o077:
            raise ValueError("The broker data directory must be private and cannot be a symlink")
        self.sandbox = sandbox
        self.delivery = delivery
        self.workspace_factory = workspace_factory
        self.browser = browser
        self.dependencies = dependencies
        self.repository_catalog = repository_catalog
        self.development_cache = development_cache
        self._locks = tuple(threading.Lock() for _ in range(16))
        self._tickets_lock = threading.Lock()
        self._tickets = {}
        self.applications = None
        self._app_init = threading.Lock()

    def dispatch(self, project, operation, args, *, cancel=None):
        envelope = Envelope(version=VERSION, project=project, operation=operation, arguments=args)
        key = digest(envelope.project.encode())
        with broker_lease(self.root), self._locks[int(key[:2], 16) % len(self._locks)]:
            if cancel is not None and cancel.is_set():
                raise ExecutionError("cancelled", "The broker request was cancelled")
            return self._dispatch(key, project, operation, envelope.arguments, cancel)

    def _dispatch(self, key, project, operation, args, cancel):
        if operation == "probe":
            return {"version": VERSION, "profile": "managed_apps_only" if self.managed_apps_only else "full",
                    "strategies": ["application"] if self.managed_apps_only else ["engineering", "repository", "application"]}
        if operation == "checkout.status":
            if args:
                raise ExecutionError("invalid_arguments", "Checkout availability takes no arguments")
            if self.managed_apps_only or self.repository_catalog is None:
                return {"available": False, "checkout": None}
            from .pinned_checkout import PinnedCheckout
            checkout = PinnedCheckout(self.repository_catalog, project, None, cancel,
                                      project_root=self.root / "projects" / key)
            return checkout.status()
        if self.managed_apps_only and not operation.startswith("application."):
            raise ExecutionError("capability_denied", "This broker serves only managed applications")
        if operation.startswith("application."):
            with self._app_init:
                if self.applications is None:
                    from .app_runtime import AppRuntime
                    self.applications = AppRuntime(self.root / "applications")
            if operation == "application.export":
                from .app_package import build_release
                if set(args) != {"revision"} or not self.delivery:
                    raise ExecutionError("invalid_arguments", "Export requires the current application revision and delivery service")
                current = self.applications.dispatch(project, "application.inspect", {})
                if current["spec"] is None or args["revision"] != current["revision"]:
                    raise ExecutionError("conflict", "The approved application revision changed")
                files, release_id = build_release(current["spec"])
                return {"revision": current["revision"], "release_id": release_id,
                        "delivery": self.delivery.publish(project, files, entry=None)}
            return self.applications.dispatch(project, operation, args)
        if operation == "browser.snapshot":
            return self._inspect_snapshot(project, args, cancel)
        if operation == "knowledge.parse":
            from .knowledge import parse_isolated

            return parse_isolated(self.sandbox, args, cancel)
        if operation == "engineering.deliver":
            return self._deliver(project, args)
        deps = self.dependencies(self.root / "dependencies" / key)
        if operation == "dependency.fetch":
            if set(args) != {"url", "sha256", "confirmation"}:
                raise ExecutionError("invalid_arguments", "Provide the approved URL, digest and confirmation")
            return deps.fetch(**args)
        workspace = self.workspace_factory(self.root / "projects" / key)
        from . import development
        cache = self.development_cache(self.root / "development-dependencies" / key)
        if operation.startswith(("checkout.", "repository.")):
            from .pinned_checkout import PinnedCheckout, CheckoutSandbox
            checkout = PinnedCheckout(self.repository_catalog, project, workspace, cancel,
                                      project_root=self.root / "projects" / key)
        if operation == "checkout.run":
            from .pinned_checkout import Pin
            value = Pin.model_validate(args)
            if not checkout.database.is_file():
                raise ExecutionError("checks_unavailable", "Attach a pinned checkout first")
            return checkout.registered_check(self.sandbox, value.commit)
        if operation == "checkout.export_adopted":
            wheels = development.LockedDependencies(workspace, cache, self.sandbox, deps).wheels()
            return checkout.export_adopted(args, wheels)
        if operation.startswith("checkout."):
            return checkout.dispatch(operation, args)
        if operation.startswith("environment."):
            return development.dispatch(self, project, workspace, cache, operation, args, cancel)
        if operation == "repository.pinned_lookup":
            return checkout.model_lookup(args)
        if operation == "repository.inspect":
            # Inspection must remain possible before an administrator grants acquisition.
            # A grant changing the verified wheel set produces a new source-and-wheel base.
            original = workspace.snapshot()
            plan = development.inspect(original, cache, self.sandbox)
            from .repository_checks import inspect as inspect_repository
            wheels = development.selected_wheels(original, cache, self.sandbox, deps, inspection=plan)
            result = dict(inspect_repository(original, source_revision(original, wheels), args, framework=checkout.framework()),
                          development=development.agent_summary(plan))
            if pinned := checkout.context():
                result["checkout"] = pinned
            return result
        if operation.startswith("repository."):
            from .repository_checks import dispatch_repository

            dependency_view = development.LockedDependencies(workspace, cache, self.sandbox, deps)
            sandbox = self.sandbox
            if operation == "repository.verify" and checkout.context():
                sandbox = CheckoutSandbox(checkout, sandbox)
            if operation in {"repository.review", "repository.adopt"}:
                checkout.assert_current_review(args)
            framework = checkout.framework() if operation in {"repository.verify", "repository.explore"} else None
            result = dispatch_repository(operation, workspace, dependency_view, sandbox, args, cancel, framework=framework)
            if operation == "repository.verify" and isinstance(sandbox, CheckoutSandbox):
                if sandbox.receipt is None:
                    raise ExecutionError("checks_unavailable", "The verifier did not run the complete pinned tree")
                result["checkout"] = sandbox.receipt
                if result.get("ok") and result.get("adoption"):
                    checkout.remember_full_check(result["adoption"], sandbox.receipt)
            return result
        if operation == "knowledge.scan":
            from .knowledge import scan_repository

            return scan_repository(workspace, args)
        if operation in _WORKSPACE_OPS:
            return workspace.invoke(operation, args)
        if operation == "browser.check":
            from .browser import BrowserCheck

            value = BrowserCommand.model_validate(args)
            check = BrowserCheck.model_validate(value.check)
            files = workspace.snapshot(worktree=value.worktree)
            wheels = development.selected_wheels(files, cache, self.sandbox, deps) if check.server == "python" else {}
            receipt, screenshot = self.browser(self.sandbox, files, check,
                                               wheels=wheels or None, cancel=cancel)
            if screenshot:
                receipt["screenshot"] = self.delivery.publish_screenshot(project, screenshot)
            return receipt
        if operation == "artifact.export":
            if set(args) - {"worktree"}:
                raise ExecutionError("invalid_arguments", "Invalid source export request")
            return self.delivery.publish(project, workspace.snapshot(worktree=args.get("worktree")), entry=None)
        if operation == "terminal.run":
            value = Terminal.model_validate(args)
            if value.argv[0] == "browser":
                raise ExecutionError("capability_denied", "Browser verification requires the typed browser strategy")
            if value.argv[0] == "document-parser":
                raise ExecutionError("capability_denied", "Document extraction requires a dedicated typed broker operation")
            for path in value.artifacts:
                source_path(path)
            files = workspace.snapshot(worktree=value.worktree)
            wheels = development.selected_wheels(files, cache, self.sandbox, deps) if value.argv[0] == "python" else {}
            result = self.sandbox.run(files, tuple(value.argv), artifacts=tuple(value.artifacts),
                                      timeout=22, cancel=cancel, wheels=wheels or None)
            receipt = self._command_receipt(value.argv, result)
            if result.artifacts and result.exit_code == 0:
                receipt["delivery"] = self.delivery.publish(project, result.artifacts)
            return receipt
        if operation == "engineering.inspect":
            if set(args) - {"worktree"}:
                raise ExecutionError("invalid_arguments", "Invalid workspace inspection request")
            files = workspace.snapshot(worktree=args.get("worktree"))
            plan = development.inspect(files, cache, self.sandbox)
            wheels = development.selected_wheels(files, cache, self.sandbox, deps, inspection=plan)
            return dict(self._inspect(files, wheels), development=development.agent_summary(plan))
        if operation == "engineering.verify":
            value = Verify.model_validate(args)
            files = workspace.snapshot(worktree=value.worktree)
            wheels = development.selected_wheels(files, cache, self.sandbox, deps)
            if self._base(files, wheels) != value.base:
                raise ExecutionError("conflict", "Source files or approved dependencies changed during the run")
            candidate = apply_edits(files, value.edits)
            if "requirements.lock" in candidate:
                wheels = development.selected_wheels(candidate, cache, self.sandbox, deps)
            return self._verify(project, candidate, value.browser, value.build_outputs, wheels, cancel)
        raise ExecutionError("capability_denied", "The execution capability is unavailable")

    def _inspect_snapshot(self, project, args, cancel):
        from .browser import BrowserCheck

        value = BrowserSnapshot.model_validate(args)
        check = BrowserCheck.model_validate(value.check)
        if (check.server != "static" or check.entry != "." or "index.html" not in value.files
                or set(value.files) - {"index.html", "page-2.html", "page-3.html"}):
            raise ExecutionError("capability_denied", "Web snapshots require a bounded static browser job")
        snapshot = {name: html.encode("utf-8") for name, html in value.files.items()}
        if any(len(data) > 32_000 for data in snapshot.values()):
            raise ExecutionError("limit", "Web snapshot exceeded its size limit")
        observation, screenshot = self.browser(self.sandbox, snapshot, check, cancel=cancel)
        return {"observation": observation,
                "screenshot": self.delivery.publish_screenshot(project, screenshot) if screenshot else None}

    @staticmethod
    def _base(files, wheels):
        return source_revision(files, wheels)

    def _inspect(self, files, wheels):
        manifest = []
        remaining = 6000
        for name, data in sorted(files.items()):
            row = {"path": name, "sha256": digest(data), "bytes": len(data)}
            if remaining > 0:
                preview = data[:min(1200, remaining)]
                try:
                    row["excerpt"] = preview.decode("utf-8")
                    remaining -= len(preview)
                except UnicodeError:
                    pass
            manifest.append(row)
        return {"base": self._base(files, wheels), "files": manifest, "wheels": list(wheels),
                "symbols": search(files, "*", "symbol")["matches"][:24],
                "dependencies": inspect_dependencies(files)["manifests"][:8]}

    @staticmethod
    def _command_receipt(argv, result):
        return {"id": uuid.uuid4().hex, "argv": list(argv), "exit_code": result.exit_code,
                "duration_ms": result.duration_ms, "stdout": result.stdout[-4000:], "stderr": result.stderr[-4000:],
                "outputs": {path: digest(data) for path, data in result.artifacts.items()}}

    def _verify(self, project, files, raw_browser, build_outputs, wheels, cancel):
        from .browser import BrowserCheck

        browser = BrowserCheck.model_validate(raw_browser)
        outputs = tuple(source_path(path) for path in build_outputs)
        if (len(set(outputs)) != len(outputs) or any(not path.startswith("dist/") for path in outputs)
                or set(outputs).intersection(files)):
            raise ExecutionError("invalid_artifacts", "Build outputs must be new and confined to dist")
        commands = []
        if any(path.endswith(".py") for path in files):
            commands.append(("python", "-m", "compileall", "-q", "."))
            if any(Path(path).name.startswith("test_") and path.endswith(".py") for path in files):
                commands.append(("python", "-m", "unittest", "discover"))
        scripts = [path for path in sorted(files) if path.endswith((".js", ".mjs"))]
        if len(scripts) > 8:
            raise ExecutionError("limit", "Candidate has too many JavaScript files for this verification profile")
        commands.extend(("node", "--check", path) for path in scripts)
        try:
            package = json.loads(files.get("package.json", b"{}"))
        except (ValueError, UnicodeError, RecursionError):
            package = {}
        package_scripts = package.get("scripts", {}) if isinstance(package, dict) else {}
        if isinstance(package_scripts, dict) and package_scripts.get("test"):
            commands.append(("npm", "test"))
        if outputs or isinstance(package_scripts, dict) and package_scripts.get("build"):
            commands.append(("npm", "run", "build"))
        receipts = []
        for argv in commands:
            expected = outputs if argv == ("npm", "run", "build") else ()
            try:
                result = self.sandbox.run(files, argv, artifacts=expected, timeout=16, cancel=cancel,
                                          wheels=(wheels or None) if argv[0] == "python" else None)
            except RuntimeError as error:
                if expected and getattr(error, "code", None) == "invalid_snapshot":
                    return {"ok": False, "commands": receipts, "browser": None,
                            "error": "Requested build outputs are missing or unsafe"}
                raise
            receipts.append(self._command_receipt(argv, result))
            if result.exit_code:
                return {"ok": False, "commands": receipts, "browser": None}
            if expected:
                if set(result.artifacts) != set(expected):
                    return {"ok": False, "commands": receipts, "browser": None, "error": "missing_build_outputs"}
                files.update(result.artifacts)
                if sum(map(len, files.values())) > MAX_PROJECT_BYTES:
                    raise ExecutionError("limit", "The built project exceeds the snapshot size limit")
        browser_result, screenshot = self.browser(
            self.sandbox, files, browser, wheels=(wheels or None) if browser.server == "python" else None, cancel=cancel,
        )
        response = {"ok": browser_result["passed"], "commands": receipts, "browser": browser_result}
        if not response["ok"]:
            return response
        with self._tickets_lock:
            self._prune_tickets()
            if len(self._tickets) >= 8:
                raise ExecutionError("limit", "The broker verification queue is full")
            ticket = uuid.uuid4().hex
            entry = browser.entry.removeprefix("./").strip("/")
            entry = (f"{entry}/index.html" if entry != "." else "index.html") if browser.server == "static" else None
            self._tickets[ticket] = (time.monotonic() + _TICKET_TTL, project, files, entry, screenshot)
        return dict(response, ticket=ticket, source_sha256=fingerprint(files))

    def _prune_tickets(self):
        now = time.monotonic()
        for key in tuple(self._tickets):
            if self._tickets[key][0] <= now:
                del self._tickets[key]

    def _deliver(self, project, args):
        if (set(args) != {"ticket"} or not isinstance(args.get("ticket"), str)
                or re.fullmatch(r"[0-9a-f]{32}", args["ticket"]) is None):
            raise ExecutionError("invalid_arguments", "A verified candidate ticket is required")
        with self._tickets_lock:
            self._prune_tickets()
            record = self._tickets.get(args["ticket"])
            if record is None or record[1] != project:
                raise ExecutionError("review_expired", "The candidate needs fresh sandbox verification")
            if len(record) == 3:
                return record[2]
            deadline, owner, files, entry, screenshot = record
            result = self.delivery.publish(project, files, entry=entry, screenshot=screenshot)
            result["source_sha256"] = fingerprint(files)
            self._tickets[args["ticket"]] = (deadline, owner, result)
            return result


class UnixBroker:
    def __init__(self, broker):
        self.broker = broker
        self._slots = asyncio.Semaphore(2)
        self._connections = set()

    async def _dispatch_connected(self, request, disconnected, cancelled):
        async with self._slots:
            if disconnected.done():
                return
            job = asyncio.create_task(asyncio.to_thread(
                self.broker.dispatch, request.project, request.operation, request.arguments, cancel=cancelled,
            ))
            try:
                return await asyncio.shield(job)
            except asyncio.CancelledError:
                # Count an interrupted job against capacity until it has finished cleanup.
                cancelled.set()
                await asyncio.gather(job, return_exceptions=True)
                raise

    async def handle(self, reader, writer):
        if len(self._connections) >= 8:
            writer.close()
            return
        task = asyncio.current_task()
        self._connections.add(task)
        work = disconnected = None
        cancelled = threading.Event()
        try:
            async with asyncio.timeout(4):
                payload = await reader.readline()
                if not payload.endswith(b"\n"):
                    return
                request = Envelope.model_validate_json(payload)
            # Watch the connection before joining the queue so abandoned messages cannot dispatch.
            disconnected = asyncio.create_task(reader.read(1))
            work = asyncio.create_task(self._dispatch_connected(request, disconnected, cancelled))
            await asyncio.wait((work, disconnected), return_when=asyncio.FIRST_COMPLETED)
            if disconnected.done():
                cancelled.set()
                return
            reply = {"version": VERSION, "result": work.result()}
        except (ValidationError, ValueError, TypeError, RecursionError, TimeoutError):
            reply = {"version": VERSION, "error": {"code": "invalid_arguments", "message": "Invalid broker request"}}
        except (ExecutionError, KeyError, PermissionError, OSError, RuntimeError) as error:
            # Only structured broker and sandbox errors carry public messages.
            code = error.code if hasattr(error, "code") else "execution_failed"
            message = str(error) if hasattr(error, "code") else "The broker operation could not be completed"
            reply = {"version": VERSION, "error": {"code": code, "message": message}}
        finally:
            if isinstance(disconnected, asyncio.Task):
                disconnected.cancel()
            if work is not None and (cancelled.is_set() or not work.done()):
                cancelled.set()
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
            if disconnected is not None:
                await asyncio.gather(disconnected, return_exceptions=True)
            # The disconnect path returns without writing a reply.
            if cancelled.is_set() or "reply" not in locals():
                writer.close()
                self._connections.discard(task)
        if "reply" not in locals() or cancelled.is_set():
            return
        try:
            async with asyncio.timeout(4):
                try:
                    frame = encode(reply)
                except ExecutionError:
                    frame = encode({"version": VERSION, "error": {"code": "limit", "message": "Broker reply exceeded its limit"}})
                writer.write(frame)
                await writer.drain()
        except (OSError, TimeoutError):
            pass
        finally:
            writer.close()
            self._connections.discard(task)

    async def shutdown(self):
        tasks = tuple(self._connections)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        applications = getattr(self.broker, "applications", None)
        if applications is not None:
            await asyncio.to_thread(applications.close)


async def serve(broker, path):
    with broker_lease(broker.root):
        await _serve(broker, path)


async def _serve(broker, path):
    parent = path.parent
    if (not path.is_absolute() or len(os.fsencode(path)) > 100 or not parent.is_dir()
            or parent.is_symlink() or parent.stat().st_uid != os.getuid() or parent.stat().st_mode & 0o077):
        raise ValueError("Use a short absolute socket path inside an owner-only directory")
    if os.path.lexists(path):
        raise ValueError("Execution broker socket path already exists")
    endpoint = UnixBroker(broker)
    server = await asyncio.start_unix_server(endpoint.handle, str(path), limit=FRAME_LIMIT)
    path.chmod(0o600)
    original = path.stat().st_ino
    finished = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, finished.set)
    try:
        async with server:
            await finished.wait()
    finally:
        await endpoint.shutdown()
        if path.exists() and path.stat().st_ino == original:
            path.unlink()


def main():
    from .delivery import DeliveryService

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", required=True, type=Path)
    parser.add_argument("--root", required=True, type=Path)
    profile = parser.add_mutually_exclusive_group(required=True)
    profile.add_argument("--image", help="Immutable OCI execution image for the full broker")
    profile.add_argument("--managed-apps-only", action="store_true",
                         help="Serve trusted declarative applications without an OCI engine")
    parser.add_argument("--engine", choices=("docker", "podman"))
    parser.add_argument("--registry-proxy", help="Explicit credential-free proxy for approved development wheel downloads")
    parser.add_argument("--repository-catalog", type=Path, help="Operator-managed directory of per-project bare Git mirrors")
    args = parser.parse_args()
    if args.managed_apps_only and (args.engine or args.registry_proxy or args.repository_catalog):
        parser.error("The engine, package proxy and repository catalog require --image")
    if args.managed_apps_only and (os.geteuid() == 0 or not hasattr(os, "pidfd_open")):
        parser.error("--managed-apps-only requires a non-root Linux broker with pidfd support")
    os.umask(0o077)
    delivery = DeliveryService()
    try:
        sandbox = None
        if args.image is not None:
            from .sandbox import ContainerSandbox
            sandbox = ContainerSandbox(engine=args.engine or "docker", image=args.image)
        cache_factory = DevelopmentCache
        if args.registry_proxy:
            from functools import partial
            from .development_cache import registry_transport
            cache_factory = partial(DevelopmentCache, transport_factory=partial(registry_transport, args.registry_proxy))
        broker = Broker(args.root, sandbox, delivery, development_cache=cache_factory, managed_apps_only=args.managed_apps_only,
                        repository_catalog=args.repository_catalog)
        asyncio.run(serve(broker, args.socket))
    finally:
        delivery.close()


if __name__ == "__main__":
    main()
