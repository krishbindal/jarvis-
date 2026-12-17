"""Live local Playwright smoke test for read-only document consent and redirects."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version
import json
from threading import Thread

from scripts.evaluate_loopback_services import require, trial


def evaluate():
    from core.action_registry import execute_action

    hits = []

    class Site(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            hits.append(self.path)
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/unexpected")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b'<body>JARVIS fixture<img src="/pixel"><script>fetch("/script")</script></body>')

    with ThreadingHTTPServer(("127.0.0.1", 0), Site) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def read(path, allow):
            url = f"http://127.0.0.1:{server.server_port}{path}"
            return trial("skill:browser", lambda: execute_action("skill:browser", "read page " + url),
                         lambda p: json.loads(p["details"]) == {"url": url}, allow)

        try:
            denied = read("/private", False)
            require(not hits, "Denied request reached the server")
            approved = read("/document", True)
            require(approved.get("output") == "JARVIS fixture", f"Read failed ({approved['status']})")
            redirected = read("/redirect", True)
            require(redirected["status"] == "fetch_failed", "Unexpected redirect status")
            require(hits == ["/document", "/redirect"], "Unexpected request")
        finally:
            server.shutdown()
            thread.join(5)

    return {"playwright": version("playwright"), "denied": denied["status"], "approved": approved["status"],
            "redirect": redirected["status"], "requests": hits}


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
