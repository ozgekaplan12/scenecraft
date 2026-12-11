"""A tiny local web app used by the live-demo tests: login (demo / demo123) + task board.
The page POSTs events to /event so tests can prove that a replay performed the same flow."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HTML = (Path(__file__).parent / "demo_app" / "index.html").read_bytes()


class DemoApp:
    def __init__(self, port: int = 0):
        self.events: list[dict] = []
        app = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(HTML)

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                try:
                    app.events.append(json.loads(self.rfile.read(n) or b"{}"))
                except ValueError:
                    pass
                self.send_response(204)
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", port), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/"
        self._t = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> "DemoApp":
        self._t.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def types(self) -> list[str]:
        return [e["type"] for e in self.events]


if __name__ == "__main__":  # python -m scenecraft.tests.demo_server  (manual runs)
    app = DemoApp(8765).start()
    print("Demo app:", app.url, "(user: demo / password: demo123)")
    threading.Event().wait()
