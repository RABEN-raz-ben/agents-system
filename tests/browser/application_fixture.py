"""Deterministic equipment design replies for the real managed-app browser scenario."""

import json
from pathlib import Path
from unittest.mock import patch

import httpx

from backend.app import create_app
from execution.broker import Broker
from execution.delivery import DeliveryService
from models import Gateway
from tests.browser.repository_fixture import with_browser_broker


PROJECT = "equipment-room"
INITIAL = "Design a Hebrew equipment inventory with a name, quantity, status and an overview."
FOLLOWUP = "Preserve the inventory, existing checks and records. Add an optional storage location."
SPEC = {
    "title": "מחסן הציוד", "locale": "he", "resource": "equipment", "singular": "פריט", "plural": "פריטי ציוד",
    "fields": [
        {"key": "name", "label": "שם הפריט", "type": "text", "required": True},
        {"key": "quantity", "label": "כמות", "type": "integer", "required": True},
        {"key": "state", "label": "מצב", "type": "choice", "required": True, "options": ["זמין", "בשימוש", "בתיקון"]},
    ], "search": ["name"], "filters": ["state"], "dashboard_group": "state",
    "tests": [
        {"name": "valid fixture item", "record": {"name": "עדשה", "quantity": 2, "state": "זמין"}, "valid": True},
        {"name": "quantity is required", "record": {"name": "עדשה", "state": "זמין"}, "valid": False},
    ],
}


def create_application_fixture(settings):
    root = Path(settings["DATA_DIR"]).parent
    socket = root / "app-broker.sock"
    cfg = dict(settings, MODEL_PROVIDER="local", MODEL_LOCAL_URL="http://127.0.0.1:1/v1",
               MODEL_LOCAL_NAME="equipment-design-fixture", RELAY_EXECUTION_SOCKET=str(socket),
               RELAY_AUTOMATIONS_DISABLED="1")

    def response(request):
        assert request.method == "POST" and request.url.path == "/v1/chat/completions" and request.url.host == "127.0.0.1"
        payload = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if payload["operator_request"] == INITIAL and payload["approved_application"] is None:
            spec = SPEC
        elif payload["operator_request"] == FOLLOWUP and payload["approved_application"]["resource"] == "equipment":
            approved = payload["approved_application"]
            spec = {**approved, "fields": [*approved["fields"], {"key": "location", "label": "מיקום", "type": "text", "required": False}]}
        else:
            raise AssertionError("Unexpected application fixture input")
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(spec, ensure_ascii=False)}}],
                                         "usage": {"prompt_tokens": 100, "completion_tokens": 300}})

    gateway = Gateway.from_env(cfg, transport=httpx.MockTransport(response))
    with patch("backend.app.Gateway.from_env", return_value=gateway):
        app = create_app(cfg)
    return with_browser_broker(app, socket, Broker(root / "browser-managed-apps", None, DeliveryService(), managed_apps_only=True))
