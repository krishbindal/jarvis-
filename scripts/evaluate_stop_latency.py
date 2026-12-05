"""Measure foreground command recovery while a local Ollama-compatible fixture delays its reply."""
import argparse
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from queue import Queue
import threading
import time
from unittest.mock import Mock, patch

from brain.providers.ollama import OllamaProvider
from core.app import JarvisApp
from core.command_control import CommandGate
from core.context_state import ContextState
from utils.events import EventBus


def trial(delay):
    request_started = threading.Event()
    response_sent = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"models": []}')

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            request_started.set()
            time.sleep(delay)
            plan = {"steps": [{"action": "open_app", "app": "notepad"}]}
            body = json.dumps({"message": {"content": json.dumps(plan)}}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)
            response_sent.set()

    controller = JarvisApp.__new__(JarvisApp)
    controller._context = ContextState()
    controller._events = EventBus()
    controller._interactions = Mock()
    controller._command_gate = CommandGate()
    controller._events.subscribe("interrupt_autonomy", controller._interrupt_active_command)
    results = Queue()
    controller._events.subscribe("command_result", results.put)
    finished = Queue()
    finish = controller._command_gate.finish

    def observe_release(token):
        finish(token)
        finished.put(time.perf_counter())

    with ExitStack() as stack:
        server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        server_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        server_thread.start()
        stack.callback(server_thread.join)
        stack.callback(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}"
        stack.enter_context(patch("brain.providers.ollama.OLLAMA_BASE", url))
        stack.enter_context(patch("brain.providers.ollama.OLLAMA_URL", url + "/api/chat"))
        stack.enter_context(patch("brain.providers.ollama._available_cache", {"value": None, "ts": 0}))
        stack.enter_context(patch("brain.providers.registry.get_providers", return_value=[OllamaProvider()]))
        stack.enter_context(patch("core.app.learn_from_interaction"))
        stack.enter_context(patch("core.app.save_interaction"))
        stack.enter_context(patch.object(controller._command_gate, "finish", side_effect=observe_release))
        dispatched = stack.enter_context(patch("automation.executor._execute_step"))
        registry = stack.enter_context(patch("core.app.execute_action"))
        agent = stack.enter_context(patch.object(controller, "_execute_tool_step"))
        controller._handle_command({"text": "arrange the workspace"})
        if not request_started.wait(5):
            raise RuntimeError("The command did not reach the fixture.")
        start = time.perf_counter()
        controller._handle_command({"text": "stop"})
        release = finished.get(timeout=delay + 5)
        controller._handle_command({"text": "open that one"})
        next_release = finished.get(timeout=5)
        next_before_reply = not response_sent.is_set()
        statuses = [results.get(timeout=1)["status"] for _ in range(3)]
        if not response_sent.wait(delay + 5):
            raise RuntimeError("The fixture did not finish.")
        return {
            "stop_to_gate_release_ms": round(1000 * (release - start), 2),
            "stop_to_followup_finished_ms": round(1000 * (next_release - start), 2),
            "followup_finished_before_response": next_before_reply,
            "statuses": statuses,
            "tool_dispatches": dispatched.call_count + registry.call_count + agent.call_count,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--delay", type=float, default=0.5, help="Fixture HTTP delay in seconds")
    args = parser.parse_args()
    if args.trials < 1 or not 0 < args.delay <= 10:
        parser.error("Use at least one trial and a delay greater than zero and at most ten seconds.")
    runs = [trial(args.delay) for _ in range(args.trials)]
    print(json.dumps({"delay_s": args.delay, "runs": runs}, indent=2))
    return int(not all(
        r["followup_finished_before_response"] and not r["tool_dispatches"]
        and r["statuses"] == ["interrupt_requested", "cancelled", "clarification_required"]
        for r in runs
    ))


if __name__ == "__main__":
    raise SystemExit(main())
