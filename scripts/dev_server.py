"""Loopback development entry point with automatic console refresh."""

from hashlib import sha256
from uuid import uuid4

import uvicorn
from uvicorn.supervisors.basereload import BaseReload

from starlette.responses import HTMLResponse, PlainTextResponse, FileResponse
from starlette.routing import Route

from backend.app import create_app
from scripts.config import ROOT


def create_dev_app():
    app = create_app()
    frontend = ROOT / "frontend"
    refresh_script = ROOT / "scripts/dev_reload.js"
    boot = uuid4().bytes

    def revision():
        digest = sha256(boot)
        for path in sorted([refresh_script, *frontend.rglob("*")]):
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            digest.update(f"{path.relative_to(ROOT)}:{stat.st_mtime_ns}:{stat.st_size}\n".encode())
        return digest.hexdigest()

    def index(request):
        html = (frontend / "index.html").read_text(encoding="utf-8")
        script = f'<script defer src="/__dev/reload.js?revision={revision()}"></script>'
        return HTMLResponse(html.replace("</head>", script + "</head>", 1))

    def script(request):
        return FileResponse(refresh_script, media_type="text/javascript")

    def version(request):
        return PlainTextResponse(revision())

    # Register development assets inside the regular ingress, before its static mount.
    app.router.routes[0:0] = [
        Route("/", index),
        Route("/index.html", index),
        Route("/__dev/reload.js", script),
        Route("/__dev/revision", version),
    ]
    return app


# Uvicorn's dependency-free watcher observes existing Python files only. Include
# package data and compare filename sets so renames, additions and removals reload.
PACKAGES = ("agents", "automation", "backend", "execution", "integrations", "lab", "memory",
            "models", "monitoring", "orchestration", "scripts", "security", "tools")


def backend_files():
    state = {}
    for package in PACKAGES:
        for directory, folders, files in (ROOT / package).walk():
            folders[:] = [folder for folder in folders
                          if not folder.startswith(".") and folder not in {"node_modules", "__pycache__"}]
            for name in files:
                path = directory / name
                if path.suffix in {".py", ".sql", ".json", ".cjs"}:
                    try:
                        stat = path.stat()
                    except FileNotFoundError:
                        continue
                    state[path] = (stat.st_mtime_ns, stat.st_size)
    return state


class SourceReload(BaseReload):
    def should_restart(self):
        self.pause()
        current = backend_files()
        changes = [path for path in self.previous.keys() | current.keys()
                   if self.previous.get(path) != current.get(path)]
        self.previous = current
        return changes

    def startup(self):
        self.reloader_name = "Relay source watcher"
        self.previous = backend_files()
        super().startup()


def main():
    # Validate configuration before binding or spawning the serving process.
    create_app()
    config = uvicorn.Config("scripts.dev_server:create_dev_app", factory=True, host="127.0.0.1",
                            port=8780, limit_concurrency=64, proxy_headers=False, access_log=False,
                            reload_delay=0.5)
    server = uvicorn.Server(config)
    with config.bind_socket() as sock:
        SourceReload(config, server.run, [sock]).run()


if __name__ == "__main__":
    main()
