"""A web server on this computer that gives the answers Fahali's server gave when answers.json was recorded."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ANSWERS = json.loads((Path(__file__).parent / "answers.json").read_text(encoding="utf-8"))["answers"]


class FahaliStub:
    """`answer` is the name of a recorded answer, or a dict to send as it is."""

    def __init__(self, answer="clear", wait_s: float = 0.0):
        self.answer = answer
        self.wait_s = wait_s
        self.asked: list[dict] = []
        self.keys: list[str] = []

    def __enter__(self) -> "FahaliStub":
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                question = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/v1/clearance/consume":
                    reply = ANSWERS["pass_used"]
                else:
                    stub.asked.append(question)
                    stub.keys.append(self.headers.get("Authorization", ""))
                    time.sleep(stub.wait_s)
                    reply = ANSWERS[stub.answer] if isinstance(stub.answer, str) else {"status": 200, "body": stub.answer}
                body = json.dumps(reply["body"]).encode()
                try:
                    self.send_response(reply["status"])
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass  # the bot stopped waiting

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, args=(0.02,), daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        self._server.shutdown()
        self._server.server_close()
