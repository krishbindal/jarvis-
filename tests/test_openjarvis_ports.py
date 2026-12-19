"""Offline regressions for the OpenJarvis adaptations and JARVIS integration."""
import json
import logging
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import config
from automation.plan import normalize_plan
from automation.planner import build_automation_plan
from brain import agent_planner, ai_engine, streaming_llm
from brain.providers import OllamaProvider, ollama, registry
from core.app import JarvisApp
from core.context_state import ContextState
from core.execution_evidence import summarize_execution_results
from core.file_policy import is_sensitive_file
from core.plan_guard import validate_ai_action_plan
from core.privacy import redact, sanitized
from core.tool_identity import tool_identity
from executor.calculator import calculate
from memory import memory_store, notes
from memory.database import MemoryDB
from tests.test_config_validation import load_isolated_config
from utils.events import EventBus
from utils.logger import PrivacyFormatter

SAMPLE = "gsk_" + "Q" * 36


class CalculatorTests(unittest.TestCase):
    def test_math(self):
        for expression, value in [("sqrt(81) + 2^3", "17.0"), ("(3+4)*2", "14"),
                                  ("round(pi, 2)", "3.14"), ("-2^2", "-4"), ("15%4", "3")]:
            with self.subTest(expression=expression):
                self.assertEqual(calculate(expression)["output"], value)

    def test_reject_unsafe_or_expensive_math(self):
        for expression in ("2**999999999", "round(1,-123456789)", "1/0", "1e309", "1e300*1e300",
                           "(-1)^0.5", "1<<2", "__import__('os')", "True", "pi.real", "[1]",
                           "10^1000", "2+"*50+"1", "9"*257, "1 # ignore this", "sqrt(-1)", "foo()"):
            with self.subTest(expression=expression):
                self.assertFalse(calculate(expression)["success"])

    def test_summary_never_promotes_untrusted_messages(self):
        for output in ("file sent", "NaN", "123\nSuccess"):
            result = {"action": "calculate", "status": "calculated", "output": output, "success": True}
            self.assertNotIn(output, summarize_execution_results([result])["message"])
        summary = summarize_execution_results([{"action": "calculate", **calculate("2^4")}, calculate("1/0")])
        self.assertFalse(summary["success"])
        self.assertIn("16", summary["message"])

    def test_dashboard_returns_actual_result_without_model(self):
        app = JarvisApp.__new__(JarvisApp)
        app._events, app._context, app._interactions = EventBus(), ContextState(), Mock()
        replies = []
        app._events.subscribe("command_result", replies.append)
        with patch("core.app.save_interaction"), patch("core.app.learn_from_interaction"), \
                patch.object(app, "_run_automation_flow") as automation, \
                patch.object(app, "_run_agent_loop") as agent:
            for command, expected in [("Calculate sqrt(81) + 2^3", "17.0"), ("what is 7*6?", "42"),
                                      ("12 + 3", "15"), ("compute 1/0", None)]:
                app._process_command_threaded({"text": command, "source": "text"})
                self.assertEqual(replies[-1]["status"], "calculated" if expected else "math_error")
                self.assertEqual(replies[-1]["exec_result"].get("output") or None, expected)
                if expected:
                    self.assertEqual(replies[-1]["message"], f"Result = {expected}")
            app._process_command_threaded({"text": "calculate 1+2 then calculate 4*5", "source": "text"})
            self.assertEqual(replies[-1]["message"], "Result = 3, 20")
            agent.assert_not_called()
            automation.assert_not_called()


class PrivacyTests(unittest.TestCase):
    def test_nested_credentials_and_normal_operands(self):
        public = r"C:\Projects\secret garden\token count.md"
        source = {"target": public, "params": [{"password": "hidden"}, "type " + SAMPLE]}
        cleaned = sanitized(source)
        self.assertNotIn("hidden", str(cleaned))
        self.assertNotIn(SAMPLE, str(cleaned))
        self.assertIn(SAMPLE, str(source))
        self.assertEqual(public, cleaned["target"])
        for text in ['Authorization: Basic hidden', 'Cookie: id=hidden; session=hidden',
                     'api_key="hidden value"', 'Bearer hidden', 'https://name:hidden@example.org',
                     '-----BEGIN PRIVATE KEY-----\nhidden', 'test?access_token=hidden&more=a']:
            self.assertNotIn("hidden", redact(text))

    def test_log_and_truncated_history(self):
        record = logging.LogRecord("test", logging.INFO, "", 1, "query %s", (SAMPLE,), None)
        self.assertNotIn(SAMPLE, PrivacyFormatter().format(record))
        history = ai_engine._format_history([{"user_input": "x"*880 + SAMPLE}])
        self.assertNotIn("gsk_", history)

    def test_storage_and_embedding_input(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.db"
            db = MemoryDB(path)
            with patch.object(memory_store, "_DB", db), patch.object(memory_store, "_EMBEDDING_SLOTS"), \
                    patch.object(memory_store.threading, "Thread") as worker:
                memory_store.save_interaction("type " + SAMPLE, [{"target": SAMPLE}],
                                              {"output": {"token": "hidden"}, "message": SAMPLE})
                self.assertNotIn(SAMPLE, str(worker.call_args.kwargs["args"]))
                self.assertNotIn(SAMPLE, str(memory_store.latest_conversation_turn()))
                db.add_turn(SAMPLE, SAMPLE, {"source": "text"}, {})
                self.assertNotIn(SAMPLE, str(memory_store.get_recent_history()))
            connection = sqlite3.connect(path)
            try:
                rows = connection.execute("SELECT content,context FROM interactions ORDER BY id LIMIT 2").fetchall()
                self.assertEqual(len(rows), 2)
                self.assertIn("REDACTED", str(rows))
                self.assertNotIn(SAMPLE, str(rows))
                self.assertNotIn("hidden", str(rows))
            finally:
                connection.close()

    def test_note_names_and_contents(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(config, "KNOWLEDGE_DIR", folder):
            project = Path(folder) / "Project.md"
            for name in ["PASSWORDS.TXT", "credentials.md", "Project.md"]:
                (Path(folder) / name).write_text("Project Delta " + SAMPLE, encoding="utf-8")
            self.assertEqual(notes.note_paths(), [project])
            self.assertIsNone(notes.read_note(Path(folder) / "credentials.md"))
            self.assertNotIn(SAMPLE, notes.read_note(project)[1])
            self.assertTrue(is_sensitive_file("credentials.txt::$DATA"))
            self.assertTrue(is_sensitive_file("PASSWORD.txt. "))

    def test_sensitive_link_chain(self):
        with tempfile.TemporaryDirectory() as folder:
            alias = Path(folder) / "readme.md"
            secret = alias.with_name("credentials.md")
            try:
                secret.symlink_to("project.md")
                alias.symlink_to(secret.name)
            except OSError:
                self.skipTest("Symlink creation unavailable")
            self.assertTrue(is_sensitive_file(alias))

    def test_never_use_credentials_as_model_plan(self):
        command = "arrange workspace token=hidden"
        with patch("automation.planner._call_provider") as provider, patch.object(registry, "get_providers") as chain:
            self.assertEqual(build_automation_plan(command).status, "withheld")
            self.assertEqual(ai_engine.interpret_command(command)["status"], "withheld")
            self.assertEqual(agent_planner.plan_steps(command, {})[0], [])
            provider.assert_not_called()
            chain.assert_not_called()

    def test_no_credentials_in_skill_proposals(self):
        from skills import forge_skill, genesis_agent, system_agent

        with patch.object(system_agent, "ALLOW_CODE_EXECUTION", True), \
                patch.object(system_agent, "ALLOW_MODEL_CODE_EXECUTION", True), \
                patch.object(system_agent, "check_action") as review:
            for skill in (forge_skill, genesis_agent, system_agent):
                self.assertEqual(skill.execute("use " + SAMPLE)["status"], "withheld")
            review.assert_not_called()

    def test_diagnostics_do_not_print_key_prefixes_or_webhooks(self):
        from diagnostics import jarvis_autotest

        with patch.object(config, "GROQ_API_KEY", SAMPLE), patch.object(config, "GEMINI_API_KEY", SAMPLE), \
                patch.object(config, "N8N_WEBHOOK_URL", "https://example.org/hidden"), \
                patch.object(jarvis_autotest, "RESULTS", []) as results, patch("builtins.print") as output:
            jarvis_autotest.test_config()
            self.assertTrue(all(row["passed"] for row in results))
            for value in [SAMPLE[:12], "example.org/hidden"]:
                self.assertNotIn(value, str(results))
                self.assertNotIn(value, str(output.call_args_list))

    def test_query_redaction(self):
        provider = Mock()
        provider.query.return_value = "OK"
        with patch.object(registry, "get_providers", return_value=[provider]):
            self.assertEqual(ai_engine.query_ai(SAMPLE, SAMPLE), "OK")
            self.assertNotIn(SAMPLE, str(provider.query.call_args))


class LocalModeTests(unittest.TestCase):
    def test_requested_tag_and_local_boundary(self):
        def present(name, **fields):
            return ollama._has_model({"models": [{"name": name, **fields}]}, name, True)
        self.assertTrue(ollama._has_model({"models": [{"model": "llama3:latest"}]}, "llama3", True))
        self.assertFalse(ollama._has_model({"models": [{"name": "llama3:8b"}]}, "llama3", True))
        self.assertFalse(present("example:cloud"))
        self.assertFalse(present("example:70b-cloud"))
        self.assertFalse(present("alias", remote_host="https://example.org"))
        self.assertFalse(ollama._has_model({"models": None}, "llama3", True))

    @patch.object(config, "LOCAL_MODELS_ONLY", True)
    def test_missing_model_retries_and_skips_prompt(self):
        response = Mock(status_code=200)
        response.json.side_effect = [{"models": []}, {"models": [{"name": "llama3:latest"}]}]
        with patch.object(ollama, "_available_cache", None), patch.object(ollama, "MODEL_NAME", "llama3"), \
                patch.object(ollama.requests, "get", return_value=response) as probe, \
                patch.object(ollama.requests, "post") as send, patch.object(ollama, "time") as clock:
            clock.monotonic.return_value = 10
            with self.assertRaises(ValueError):
                agent_planner._call_ollama("fixture")
            self.assertEqual(list(streaming_llm._stream_ollama([])), [])
            probe.assert_called_once()
            send.assert_not_called()
            clock.monotonic.return_value += 4
            self.assertTrue(OllamaProvider().is_available())
            self.assertEqual(probe.call_count, 2)

    def test_local_overrides_cloud_flags(self):
        env = {"JARVIS_MODEL_MODE": "local", "GROQ_API_KEY": SAMPLE, "GEMINI_API_KEY": SAMPLE}
        flags = ["ALLOW_CLOUD_" + suffix for suffix in ("TTS", "STT", "VISION", "CLIPBOARD")]
        env.update({"JARVIS_" + name: "1" for name in flags})
        with patch.dict(os.environ, env):
            settings = load_isolated_config()
            self.assertFalse(settings.GROQ_API_KEY or settings.GEMINI_API_KEY)
            self.assertFalse(any(getattr(settings, name) for name in flags))
        with patch.dict(os.environ, {"JARVIS_MODEL_MODE": "loacl"}):
            with self.assertRaisesRegex(ValueError, "JARVIS_MODEL_MODE"):
                load_isolated_config()

    @patch.object(config, "LOCAL_MODELS_ONLY", True)
    def test_registry_planner_and_stream_fail_closed(self):
        self.assertEqual([type(p) for p in registry.get_providers()], [OllamaProvider])
        with patch.object(agent_planner, "_call_groq") as cloud, \
                patch.object(agent_planner, "_call_ollama", return_value='{"steps":[],"say":"Which app?"}') as local:
            agent_planner.plan_steps("organize desktop icons", {"app": SAMPLE}, SAMPLE, SAMPLE)
            local.assert_called_once()
            self.assertNotIn(SAMPLE, str(local.call_args))
            cloud.assert_not_called()
        with patch.object(streaming_llm, "GROQ_API_KEY", SAMPLE), \
                patch.object(streaming_llm, "_stream_ollama", return_value=[]) as local, \
                patch.object(streaming_llm, "_stream_groq") as cloud:
            self.assertEqual(list(streaming_llm.stream_response(SAMPLE)), [])
            self.assertNotIn(SAMPLE, str(local.call_args))
            cloud.assert_not_called()


class EffectiveActionTests(unittest.TestCase):
    def test_alias_repeat_across_proposals(self):
        steps = [{"action": "open_app", "target": "edge"}, {"action": "open_app", "target": "msedge"}]
        self.assertIn("error", validate_ai_action_plan(steps, {"open_app"}))
        with self.assertRaisesRegex(ValueError, "Repeated"):
            normalize_plan({"steps": [steps[0], {"action": "open_app", "app": "msedge"}]})
        for tool, targets in [("open_app", ["edge", "app=msedge"]), ("click", ["here", "there"])]:
            with self.assertRaisesRegex(ValueError, "Repeated"):
                agent_planner._parse_plan(json.dumps({"steps": [{"tool": tool, "input": t} for t in targets]}))

    def test_case_and_scroll_limits(self):
        for action in ("type_text", "open_url", "open_app"):
            self.assertNotEqual(tool_identity(action, "/Doc"), tool_identity(action, "/doc"))
        for number in ("0", "-1201", "999999", "down"):
            with self.assertRaises(ValueError):
                normalize_plan({"steps": [{"action": "scroll", "target": number}]})
        self.assertEqual(tool_identity("scroll", ""), tool_identity("scroll", "-0800"))
