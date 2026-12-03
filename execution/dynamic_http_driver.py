"""Private synthetic loopback fixture executed by the OCI controller UID."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Lock
from time import sleep


CONTROL = Path("/tmp/relay-controller/dynamic-http")
TRACE = CONTROL / "requests.json"
PORT = 4273


def main():
    config = json.loads((CONTROL / "fixture.json").read_text(encoding="utf-8"))
    requests = []
    indexes = {}
    token = "Bearer " + config["token"]
    lock = Lock()
    TRACE.write_text("[]", encoding="utf-8")

    def record(path, authorization):
        authorized = authorization == token
        with lock:
            # Record unauthorized requests too. Only a bounded prefix is needed
            # because its length is strictly greater than every accepted trace.
            if len(requests) >= 32:
                return None, authorized
            requests.append([path[:200], authorized])
            trace_next = TRACE.with_suffix(".next")
            trace_next.write_text(json.dumps(requests), encoding="utf-8")
            trace_next.replace(TRACE)
            index = indexes.get(path, 0)
            if authorized:
                indexes[path] = index + 1
            return index, authorized

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            index, authorized = record(self.path, self.headers.get("Authorization"))
            if index is None:
                self.send_error(429)
                return
            if not authorized:
                self.send_error(401)
                return
            replies = config["fixture"].get(self.path, ())
            if index >= len(replies):
                self.send_error(404)
                return
            reply = replies[index]
            if reply.get("disconnect"):
                self.close_connection = True
                return
            sleep(reply.get("delay", 0))
            body = json.dumps(reply.get("body", {})).encode("utf-8")
            self.send_response(reply["status"])
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for name, value in reply.get("headers", {}).items():
                self.send_header(name, value)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def send_error(self, code, message=None, explain=None):
            if self.command != "GET":
                record(f"{self.command} {getattr(self, 'path', '')}", self.headers.get("Authorization") if hasattr(self, "headers") else None)
            super().send_error(code, message, explain)

    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as service:
        service.serve_forever(poll_interval=.05)


if __name__ == "__main__":
    main()
