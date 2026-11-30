"""Call-scoped capabilities granted by trusted application code, never by a model."""
import errno
import threading

from memory.store import identifier
from .workspace import Workspace


class ToolRegistry:
    def __init__(self, store, workspace_root):
        self.store = store
        self.workspace = Workspace(workspace_root)
        self._lock = threading.RLock()
        self._handlers = {
            "memory.search": (self._search, {"query"}, {"scope"}),
            "files.read": (self.workspace.read, {"path"}, set()),
            "files.create": (self.workspace.create, {"path", "content"}, set()),
        }

    def _search(self, project, actor, query, scope="shared"):
        if scope != "shared":
            raise PermissionError("This tool can only search shared project knowledge")
        return {"items": self.store.search(project, actor, query, scope=scope)}

    def invoke(self, agent, project, name, args, allowed_tools=()):
        identifier(agent)
        identifier(project)
        event = {"project": project, "tool": str(name)[:64]}
        try:
            if not isinstance(name, str) or name not in self._handlers or name not in allowed_tools:
                raise PermissionError("Tool is not permitted")
            handler, required, optional = self._handlers[name]
            if not isinstance(args, dict) or not required <= args.keys() <= (required | optional):
                raise ValueError("Invalid tool arguments")
            with self._lock:
                if name == "memory.search":
                    result = handler(project, agent, **args)
                else:
                    result = self._file_call(handler, project, **args)
        except (ValueError, KeyError, OSError) as exc:
            self.store.audit(agent, "tool.denied", dict(event, reason=type(exc).__name__))
            raise
        self.store.audit(agent, "tool.used", event)
        return result

    @staticmethod
    def _file_call(handler, *args, **kwargs):
        try:
            return handler(*args, **kwargs)
        except FileNotFoundError:
            raise KeyError("Workspace file unavailable") from None
        except FileExistsError:
            raise ValueError("Workspace file already exists") from None
        except OSError as exc:
            if exc.errno in {errno.ELOOP, errno.ENOTDIR, errno.EISDIR, errno.ENXIO}:
                raise PermissionError("Workspace entry is not a permitted file or directory") from None
            raise

    def request_delete(self, actor, project, path):
        with self._lock:
            signature = self._file_call(self.workspace.fingerprint, project, path)
            return self.store.request_file_delete(actor, project, path, signature)

    def approvals(self, limit=100, project=None):
        return self.store.approvals(limit, project)

    def decide(self, request_id, actor, role, approve):
        if role != "admin":
            self.store.audit(actor, "approval.denied", {"id": str(request_id)[:64]})
            raise PermissionError("Administrator decision required")
        if not isinstance(approve, bool):
            raise ValueError("Explicit approval decision required")
        with self._lock:
            record = self.store.claim_delete(request_id, actor, approve)
            if record["status"] == "expired":
                raise ValueError("Approval expired")
            if record["status"] == "rejected":
                return record
            try:
                self._file_call(self.workspace.delete_bound, record["project"], record["path"], record["fingerprint"])
            except (ValueError, KeyError, OSError):
                self.store.finish_delete(request_id, False)
                raise
            return self.store.finish_delete(request_id, True)
