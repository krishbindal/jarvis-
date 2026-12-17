"""Exercise real local services in a standalone test process using only synthetic data.

No production mail, configured webhook, or user MCP config is used. Run only
with trusted local installations of the optional service dependencies.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from email import policy
from email.parser import BytesParser
from importlib.metadata import version
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import ssl
import subprocess
import tempfile
import time
from unittest.mock import patch


def require(condition, label):
    if not condition:
        raise RuntimeError(label)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def trial(action, operation, matches, allow):
    """Simulate the local user's decision only for this single fixture request."""
    from core.action_policy import get_action_approvals
    from utils.events import EventBus

    bus = EventBus()
    approvals = get_action_approvals()
    prompts = []

    def decide(payload):
        valid = False
        try:
            valid = payload["action"] == action and matches(payload)
        finally:
            prompts.append(valid)
            approvals.respond(payload["request_id"], valid and allow and len(prompts) == 1)

    bus.subscribe("action_approval_requested", decide)
    approvals.configure(bus)
    approvals.set_ui_ready(True)
    try:
        with ThreadPoolExecutor(max_workers=1) as worker:
            result = worker.submit(operation).result(timeout=60)
        require(prompts == [True], "Unexpected approval details or count")
        if not allow:
            require(result["status"] == "approval_required", "Unexpected denial status")
        return result
    finally:
        approvals.configure(None)


def smtp(directory):
    from aiosmtpd.controller import Controller
    from aiosmtpd.smtp import AuthResult, LoginPassword
    import config
    from core.action_registry import execute_action

    server_cert, key = directory / "server.pem", directory / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", str(key), "-out", str(server_cert), "-days", "1"],
                   check=True, timeout=30, stderr=subprocess.DEVNULL)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(server_cert, key)
    mail = []
    sender, recipient = "sender@example.invalid", "probe@example.invalid"
    password = secrets.token_hex(12)
    body = "Review JARVIS and then stop " + secrets.token_hex(12)

    def authenticate(server, session, envelope, mechanism, data):
        valid = (session.ssl is not None and isinstance(data, LoginPassword)
                 and data.login == sender.encode() and data.password == password.encode())
        return AuthResult(success=valid, handled=valid)

    class Sink:
        async def handle_DATA(self, server, session, envelope):
            message = BytesParser(policy=policy.default).parsebytes(envelope.content)
            mail.append((session.authenticated, bool(session.ssl), envelope.rcpt_tos,
                         message.get_content().rstrip("\r\n")))
            return "250 accepted locally"

    port = free_port()
    server = Controller(Sink(), hostname="127.0.0.1", port=port, tls_context=tls,
                        require_starttls=True, auth_required=True, authenticator=authenticate)
    server.start()
    try:
        def operation():
            return execute_action("skill:communication", f"email to {recipient} saying {body}")

        def matches(payload):
            details = json.loads(payload["details"])
            return (details["Recipient"] == recipient and details["Message"] == body
                    and details["Sender"] == sender and details["Server"] == f"127.0.0.1:{port}"
                    and password not in str(payload))

        with patch.multiple(config, EMAIL_USER=sender, EMAIL_PASS=password, SMTP_SERVER="127.0.0.1", SMTP_PORT=port), \
                patch.dict(os.environ, SSL_CERT_FILE=str(server_cert)):
            trial("skill:communication", operation, matches, False)
            require(not mail, "Denied SMTP request delivered")
            result = trial("skill:communication", operation, matches, True)
        require(result["status"] == "smtp_accepted" and mail == [(True, True, [recipient], body)],
                "Expected one authenticated, TLS-protected local delivery with the reviewed body")
        return {"aiosmtpd": version("aiosmtpd"), "denied_messages": 0, "accepted_messages": len(mail),
                "authenticated": True, "tls": True, "recipient_and_body_matched": True}
    finally:
        server.stop()


def filesystem(directory, package):
    from core.mcp_hub import MCPHub

    sandbox = directory / "files"
    sandbox.mkdir()
    path = sandbox / "Probe.txt"
    content = secrets.token_hex(12)
    path.write_text(content, encoding="utf-8")
    settings = directory / "servers.json"
    settings.write_text(json.dumps({"mcpServers": {"fixture": {
        "command": shutil.which("node"), "args": [str(package / "dist/index.js"), str(sandbox)],
        "env": {"HOME": str(directory), "USERPROFILE": str(directory)},
    }}}), encoding="utf-8")
    hub = MCPHub(str(settings))
    action = "mcp:fixture:read_text_file"
    args = {"path": str(path)}
    try:
        require(hub.start() and action in hub.get_available_tools(), "MCP server unavailable")

        def operation():
            return hub.call_tool(action, args)

        def matches(payload):
            return json.loads(payload["details"].split("JSON payload:\n")[1]) == args

        trial(action, operation, matches, False)
        result = trial(action, operation, matches, True)
        require(result.get("success") and any(getattr(block, "text", None) == content
                                             for block in result["output"]), "Wrong MCP file content")
    finally:
        require(hub.stop(), "MCP shutdown failed")
    return {"package": json.loads((package / "package.json").read_text())["version"],
            "denied_status": "approval_required", "approved_read_exact": True, "clean_stop": True}


def webhook(directory, package):
    import config
    from core.action_registry import execute_action
    from executor.python_runner import _child_environment

    fixture = Path(__file__).resolve().parent / "fixtures" / "local_n8n.json"
    port = free_port()
    env = dict(_child_environment(), HOME=str(directory), USERPROFILE=str(directory), N8N_USER_FOLDER=str(directory),
               N8N_PORT=str(port), N8N_LISTEN_ADDRESS="127.0.0.1", N8N_HOST="127.0.0.1",
               N8N_PROTOCOL="http", N8N_RUNNERS_BROKER_LISTEN_ADDRESS="127.0.0.1",
               N8N_RUNNERS_BROKER_PORT=str(free_port()), N8N_DIAGNOSTICS_ENABLED="false",
               N8N_VERSION_NOTIFICATIONS_ENABLED="false", N8N_TEMPLATES_ENABLED="false",
               N8N_PERSONALIZATION_ENABLED="false", N8N_PUBLIC_API_DISABLED="true",
               N8N_COMMUNITY_PACKAGES_ENABLED="false", N8N_LICENSE_AUTO_RENEW_ENABLED="false",
               N8N_LOG_LEVEL="error")
    command = ["node", str(package / "bin/n8n")]
    for options in (["import:workflow", f"--input={fixture}"], ["publish:workflow", "--id=JarvisLocalCheck"]):
        subprocess.run(command + options, env=env, cwd=directory, check=True, timeout=90, stdout=subprocess.DEVNULL)
    process = subprocess.Popen(command + ["start"], env=env, cwd=directory, stdout=subprocess.DEVNULL)
    try:
        db_path = directory / ".n8n" / "database.sqlite"
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
            deadline = time.monotonic() + 90
            while True:
                require(process.poll() is None and time.monotonic() < deadline, "n8n startup failed")
                if db.execute("select workflowId,webhookPath from webhook_entity").fetchall() == [
                    ("JarvisLocalCheck", "jarvis-proof")
                ]:
                    break
                time.sleep(0.25)
            origin = f"http://127.0.0.1:{port}"
            probe = secrets.token_hex(12)
            previous = secrets.token_hex(12)

            def operation():
                return execute_action("trigger_n8n", "test", {"probe": probe}, previous_result={"output": previous})

            def matches(payload):
                body = json.loads(payload["details"].split("JSON payload:\n")[1])
                return origin in payload["summary"] and body == {"action": "test", "data": {"probe": probe}}

            with patch.object(config, "N8N_WEBHOOK_URL", origin + "/webhook/jarvis-proof"):
                trial("trigger_n8n", operation, matches, False)
                require(db.execute("select count(*) from execution_entity").fetchone() == (0,), "Unexpected execution")
                result = trial("trigger_n8n", operation, matches, True)
            require(result.get("status") == "webhook_accepted", "Webhook submission failed")
            deadline = time.monotonic() + 10
            while True:
                rows = db.execute("select status,finished,data from execution_entity "
                                  "join execution_data on execution_entity.id=execution_data.executionId").fetchall()
                if len(rows) == 1 and rows[0][0:2] == ("success", 1):
                    break
                require(time.monotonic() < deadline, "Expected exactly one successful execution")
                time.sleep(0.1)
            require(probe in rows[0][2] and previous not in rows[0][2], "Wrong workflow payload")
        return {"n8n": json.loads((package / "package.json").read_text())["version"],
                "denied_executions": 0, "approved_executions": 1, "http_status": result["http_status"],
                "workflow_status": "success", "probe_matched": True, "previous_result_absent": True}
    finally:
        process.terminate()
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise RuntimeError("n8n shutdown timed out")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--smtp", action="store_true")
    parser.add_argument("--filesystem", type=Path, help="Trusted @modelcontextprotocol/server-filesystem package directory")
    parser.add_argument("--n8n", type=Path, help="Trusted n8n package directory")
    args = parser.parse_args()
    if not any((args.smtp, args.filesystem, args.n8n)):
        parser.error("Select one or more services")
    os.environ.update(PYTHON_DOTENV_DISABLED="1", NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
    report = {"scope": "isolated loopback services, synthetic inputs and scripted approval decisions"}
    for name, selected, check in (("smtp", args.smtp, smtp), ("filesystem", args.filesystem, filesystem),
                                  ("n8n", args.n8n, webhook)):
        if selected:
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder).resolve()
                report[name] = check(root) if selected is True else check(root, selected.resolve())
            print(name, "passed", flush=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
