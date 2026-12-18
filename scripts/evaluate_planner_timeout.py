"""Measure the real structured HTTP read timeout with a delayed loopback response."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import time
from unittest.mock import patch

from brain.providers import ollama
from config import LOCAL_PLANNER_TIMEOUT
import requests


def evaluate():
    delay = 10.25
    if LOCAL_PLANNER_TIMEOUT < 12:
        raise SystemExit("Set JARVIS_LOCAL_PLANNER_TIMEOUT to at least 12 seconds for this check.")
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            hits.append(request.get("format"))
            time.sleep(delay)
            self.send_response(200)
            self.end_headers()
            try:
                self.wfile.write(b'{"done":true,"message":{"content":"fixture"}}')
            except BrokenPipeError:
                pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        provider = ollama.OllamaProvider()
        endpoint = f"http://127.0.0.1:{server.server_port}/api/chat"
        schema = {"type": "string"}
        try:
            with patch.object(ollama, "OLLAMA_URL", endpoint), patch.object(provider, "is_available", return_value=True):
                start = time.monotonic()
                try:
                    answer = provider.query_json("fixture", "fixture", schema)
                except requests.Timeout:
                    answer = None
                elapsed = time.monotonic() - start
        finally:
            server.shutdown()
            worker.join(2)
    return {"delay_s": delay, "timeout_s": LOCAL_PLANNER_TIMEOUT, "elapsed_s": round(elapsed, 3),
            "requests": len(hits), "passed": answer == "fixture" and hits == [schema] and elapsed >= delay}


if __name__ == "__main__":
    report = evaluate()
    print(json.dumps(report, indent=2))
    raise SystemExit(int(not report["passed"]))
