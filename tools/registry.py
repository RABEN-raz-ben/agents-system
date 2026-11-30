"""Call-scoped capabilities granted by trusted application code, never by a model."""
import errno
import threading
import uuid
from dataclasses import dataclass
from typing import Callable

from pydantic import ValidationError

from memory.store import identifier
from .protocol import (Arguments, FileCreate, FileRead, MemorySearch, ModelMemorySearch, ToolCall,
                       ToolReceipt, TOOL_PROTOCOL_VERSION)
from .workspace import Workspace


@dataclass(frozen=True)
class _Entry:
    handler: Callable
    arguments: type[Arguments]
    description: str
    model_arguments: type[Arguments] | None = None
    model_result: Callable | None = None


def _shared_evidence(result):
    return {"items": [
        {"id": item["id"], "title": item["title"], "content": item["content"][:640],
         "truncated": len(item["content"]) > 640} for item in result["items"]
    ]}


class ToolRegistry:
    def __init__(self, store, workspace_root):
        self.store = store
        self.workspace = Workspace(workspace_root)
        self._lock = threading.RLock()
        self._handlers = {
            "memory.search": _Entry(self._search, MemorySearch, "Search shared notes in the current project",
                                    ModelMemorySearch, _shared_evidence),
            "files.read": _Entry(self._read, FileRead, "Read a scoped workspace file"),
            "files.create": _Entry(self._create, FileCreate, "Create a scoped workspace file without overwriting it"),
        }

    def _search(self, project, actor, query, scope="shared"):
        if scope != "shared":
            raise PermissionError("This tool can only search shared project knowledge")
        return {"items": self.store.search(project, actor, query, scope=scope)}

    def _read(self, project, actor, path):
        return self._file_call(self.workspace.read, project, path)

    def _create(self, project, actor, path, content):
        return self._file_call(self.workspace.create, project, path, content)

    def invoke(self, agent, project, name, args, allowed_tools=()):
        """Keep the existing trusted-call results and exception semantics."""
        return self._invoke(agent, project, name, args, allowed_tools)

    def _invoke(self, agent, project, name, args, allowed_tools, *, receipt_id=None):
        identifier(agent)
        identifier(project)
        event = {"project": project, "tool": str(name)[:64]}
        if receipt_id is not None:
            event["receipt_id"] = receipt_id
        try:
            if not isinstance(name, str) or name not in self._handlers or name not in allowed_tools:
                raise PermissionError("Tool is not permitted")
            entry = self._handlers[name]
            try:
                values = entry.arguments.model_validate(args).model_dump()
            except ValidationError:
                raise ValueError("Invalid tool arguments") from None
            with self._lock:
                result = entry.handler(project, agent, **values)
        except (ValueError, KeyError, OSError) as exc:
            self.store.audit(agent, "tool.denied", dict(event, reason=type(exc).__name__))
            raise
        self.store.audit(agent, "tool.used", event)
        return result

    def describe(self):
        return [{"name": name, "version": TOOL_PROTOCOL_VERSION, "description": entry.description,
                 "model_callable": entry.model_arguments is not None}
                for name, entry in self._handlers.items()]

    def model_tools(self, allowed_tools):
        return [{"name": name, "version": TOOL_PROTOCOL_VERSION, "description": entry.description,
                 "arguments": entry.model_arguments.model_json_schema()}
                for name, entry in self._handlers.items() if name in allowed_tools and entry.model_arguments is not None]

    def dispatch_model(self, agent, project, payload, *, allowed_tools=()) -> ToolReceipt:
        """Accept a versioned call with capabilities fixed by the executing step."""
        identifier(agent)
        identifier(project)
        receipt: ToolReceipt = {"version": TOOL_PROTOCOL_VERSION, "id": uuid.uuid4().hex, "call_id": None,
                                "tool": None, "status": "error", "result": None, "error": None}

        def rejected(code, message):
            self.store.audit(agent, "tool.denied", {"project": project, "tool": receipt["tool"],
                             "receipt_id": receipt["id"], "reason": code})
            receipt["error"] = {"code": code, "message": message, "retryable": False}
            return receipt

        try:
            if not isinstance(payload, dict) or type(payload.get("version")) is not int:
                raise ValueError("Invalid tool call")
            call = ToolCall.model_validate(payload)
        except ValueError:
            return rejected("invalid_call", "Malformed or unsupported tool call")
        receipt["call_id"] = call.id
        entry = self._handlers.get(call.name)
        if entry is not None:
            receipt["tool"] = call.name
        if (entry is None or entry.model_arguments is None or entry.model_result is None
                or call.name not in allowed_tools or agent == "user"):
            return rejected("capability_denied", "Tool is not permitted for this step")
        try:
            args = entry.model_arguments.model_validate(call.arguments).model_dump()
        except ValidationError:
            return rejected("invalid_arguments", "Tool arguments did not match the schema")
        try:
            result = self._invoke(agent, project, call.name, args, allowed_tools, receipt_id=receipt["id"])
        except ValueError:
            receipt["error"] = {"code": "invalid_arguments", "message": "Invalid tool arguments", "retryable": False}
        except PermissionError:
            receipt["error"] = {"code": "capability_denied", "message": "Tool action denied", "retryable": False}
        except (KeyError, OSError):
            receipt["error"] = {"code": "tool_unavailable", "message": "Tool resource unavailable", "retryable": False}
        else:
            receipt.update(status="ok", result=entry.model_result(result))
        return receipt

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
