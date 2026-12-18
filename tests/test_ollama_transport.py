"""Local model requests must not forward prompts outside the intended endpoint."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import threading
import unittest
from unittest.mock import Mock, patch

from brain import agent_planner, streaming_llm
from brain.providers import ollama


class LocalModelTransportTests(unittest.TestCase):
    def test_structured_request_and_compatibility_retry_honor_timeout(self):
        provider = ollama.OllamaProvider()
        good = Mock(status_code=200)
        good.json.return_value = {"done": True, "message": {"content": "reply"}}
        with (
            patch.object(provider, "is_available", return_value=True),
            patch.object(ollama, "LOCAL_PLANNER_TIMEOUT", 23),
            patch.object(ollama.requests, "post", side_effect=[
                Mock(status_code=400, text="unsupported format"), good, good,
            ]) as post,
        ):
            self.assertEqual(provider.query_json("rules", "command", {}), "reply")
            self.assertEqual(provider.query("rules", "hello"), "reply")
        self.assertEqual([call.kwargs["timeout"] for call in post.call_args_list],
                         [23, 23, ollama.NORMAL_TIMEOUT + 2])

    def test_missing_or_invalid_completion_is_never_a_plan(self):
        for meta in ({}, {"done": "true"}, {"done": 1}, {"done": True, "error": "failed"}):
            response = Mock(status_code=200)
            response.json.return_value = {"response": '{"steps":[]}', **meta}
            with self.subTest(meta=meta), self.assertRaises(ValueError):
                ollama.completed_response(response)

    def test_local_requests_ignore_proxy_and_refuse_cross_endpoint_redirects(self):
        hits = []

        class Redirect(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                hits.append(self.path)
                if self.path == "/unexpected":
                    self.send_response(400)
                else:
                    self.send_response(307)
                    self.send_header("Location", "/unexpected")
                self.end_headers()

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Redirect))
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        root = f"http://127.0.0.1:{server.server_port}"
        env = {"no_proxy": "", "NO_PROXY": "", "http_proxy": root, "HTTP_PROXY": root,
               "all_proxy": root, "ALL_PROXY": root}
        provider = ollama.OllamaProvider()
        with (patch.dict(os.environ, env), patch.object(provider, "is_available", return_value=True),
              patch.object(ollama, "OLLAMA_URL", root + "/chat"),
              patch.object(agent_planner, "OLLAMA_URL", root + "/generate"),
              patch.object(streaming_llm, "OLLAMA_CHAT_URL", root + "/stream")):
            with self.assertRaises(ValueError):
                provider.query_json("system", "fixture", {})
            with self.assertRaises(ValueError):
                provider.generate_command("system", "", "fixture")
            with self.assertRaises(ValueError):
                agent_planner._call_ollama("fixture")
            self.assertEqual(list(streaming_llm._stream_ollama([])), [])
        self.assertEqual(hits, ["/chat", "/chat", "/generate", "/stream"])
