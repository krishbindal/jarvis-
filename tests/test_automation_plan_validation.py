"""Malformed automation proposals cannot become shorter executable tasks."""
import json
import threading
import unittest
from unittest.mock import Mock, patch

from automation.plan import normalize_plan
from automation.planner import build_automation_plan
from brain.providers.base import ProviderWithheldAnswer
from core.app import JarvisApp
from core.command_control import ProviderStopped, command_scope
from core.context_state import ContextState
from utils.events import EventBus


class AutomationPlanValidationTests(unittest.TestCase):
    def setUp(self):
        self.first = Mock(spec=["query", "name"])
        self.second = Mock(spec=["query", "name"])
        self.first.name, self.second.name = "first", "second"
        self.enterContext(patch("brain.providers.registry.get_providers", return_value=[self.first, self.second]))
        self.command = "Use the demonstration instructions"

    def test_whole_plan_rejected_when_a_later_step_is_invalid(self):
        prefix = {"action": "search", "target": "Maple"}
        for bad in (
            {"action": "observe_label"}, {"action": "open_app", "app": "calc", "target": "notepad"},
            {"action": "open_url", "target": "missing URL"}, {"action": "type", "target": ["Maple"]},
            {"action": "type", "target": "汉字"}, {"action": "scroll", "target": "many"},
            {"action": "type", "tool": "click", "target": "a"},
            {"action": "type", "input": "a", "value": "b"}, prefix, {**prefix, "reason": "retry"}, "malformed",
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize_plan({"steps": [prefix, bad]})

    def test_fallback_starts_from_a_complete_replacement_plan(self):
        self.first.query.return_value = json.dumps({"steps": [{"action": "missing"}, {"action": "click"}]})
        self.second.query.return_value = json.dumps({"steps": [
            {"tool": "type", "input": "  Exact\nText "}, {"action": "scroll", "value": -2},
        ]})
        plan = build_automation_plan(self.command)
        self.assertEqual([(s.action, s.target) for s in plan.steps], [("type", "  Exact\nText "), ("scroll", "-2")])
        self.assertEqual(plan.source, "second")

    def test_rejects_oversized_conflicting_and_nonobject_proposals(self):
        for raw in (
            json.dumps({"steps": [{"action": "search", "target": str(i)} for i in range(7)]}),
            '{"steps":[],"steps":[{"action":"click"}]}', '[{"steps":[{"action":"click"}]}]',
            'residual prose {"steps":[{"action":"click"}]}', '{"_provider":"fake","steps":[]}', "x"*32769,
        ):
            with self.subTest(raw=raw[:90]):
                self.first.query.return_value = raw
                self.second.query.side_effect = TimeoutError()
                plan = build_automation_plan(self.command)
                self.assertFalse(plan.is_actionable())
                self.assertEqual(plan.status, "invalid_plan")

    def test_worker_dispatches_nothing_for_invalid_withheld_or_question(self):
        app = JarvisApp.__new__(JarvisApp)
        app._events, app._context, app._interactions = EventBus(), ContextState(), Mock()
        results = []
        app._events.subscribe("command_result", results.append)
        with (
            patch("core.app.save_interaction"), patch("core.app.learn_from_interaction"),
            patch("automation.executor._execute_step") as automation, patch("core.app.execute_action") as tool,
            patch.object(app, "_run_agent_loop") as agent,
        ):
            for raw, status in [
                ('{"steps":[{"action":"unknown"},{"action":"click"}]}', "invalid_plan"),
                ('{"message":"Which label?","steps":[{"action":"click"}]}', "clarification_required"),
                (ProviderWithheldAnswer(), "withheld"),
            ]:
                with self.subTest(status=status):
                    self.first.query.side_effect = [raw]
                    self.second.query.reset_mock()
                    self.second.query.side_effect = TimeoutError()
                    app._process_command_threaded({"text": self.command})
                    self.assertEqual(results[-1]["status"], status)
                    self.assertFalse(results[-1]["success"])
                    self.assertEqual(results[-1]["steps"], [])
                    if status != "invalid_plan":
                        self.second.query.assert_not_called()
            automation.assert_not_called()
            tool.assert_not_called()
            agent.assert_not_called()

    def test_transport_outage_and_ordinary_abstention_preserve_handoff(self):
        self.first.query.side_effect = self.second.query.side_effect = TimeoutError()
        self.assertEqual(build_automation_plan(self.command).source, "no_match")
        self.first.query.side_effect = None
        self.first.query.return_value = '```json\n{"steps":[]}\n```'
        self.second.query.reset_mock()
        self.assertEqual(build_automation_plan(self.command).status, "")
        self.second.query.assert_not_called()

    def test_cancellation_between_providers_prevents_further_queries(self):
        stop = threading.Event()
        def stop_during_query(*args):
            stop.set()
            return '{"steps":[{"action":"click"}]}'
        self.first.query.side_effect = stop_during_query
        with command_scope(stop), self.assertRaises(ProviderStopped):
            build_automation_plan(self.command)
        self.second.query.assert_not_called()

    def test_unverified_address_blocks_every_step_in_both_planners(self):
        from brain.agent_planner import plan_steps
        from core.target_reference import URL_QUESTION

        url = "https://www.example.com"
        command = "Find the website I had in mind and go there."
        context = {"current_url": url}
        for action in ("open_url", "download", "open_app"):
            self.first.query.return_value = json.dumps({"steps": [
                {"action": "type", "target": "Maple"}, {"action": action, "target": url}],
                "message": "The website has been opened."})
            plan = build_automation_plan(command, context)
            self.assertEqual((plan.steps, plan.status, plan.message), ([], "clarification_required", URL_QUESTION))
        for tool in ("open_url", "open_app"):
            proposed = {"steps": [{"tool": "type_text", "input": "Maple"}, {"tool": tool, "input": url}]}
            with patch("brain.agent_planner._call_groq", return_value=json.dumps(proposed)):
                self.assertEqual(plan_steps(command, context), ([], URL_QUESTION))

    def test_complete_addresses_and_explicit_current_page_references(self):
        from core.target_reference import has_grounded_url

        url = "https://Example.org/Guide?q=A#Top"
        self.assertTrue(has_grounded_url(url, "Use https://example.org/Guide?q=A#Top."))
        self.assertTrue(has_grounded_url(url, "Reopen this page", url))
        for other in (url.lower(), url + "More", url.replace(".org", ".org.example"),
                      url.replace("https", "http"), url.replace("q=A", "q=AA")):
            self.assertFalse(has_grounded_url(url, "Use " + other, url))
        self.first.query.return_value = json.dumps({"steps": [{"action": "open_url", "target": url}],
                                                   "message": "Opened the page."})
        plan = build_automation_plan("Direct the browser to " + url)
        self.assertTrue(plan.is_actionable())
        self.assertEqual(plan.message, "")

    def test_ollama_requests_schema_and_falls_back_on_format_error(self):
        from automation.plan import AUTOMATION_SCHEMA
        from brain.providers.ollama import OllamaProvider

        good = Mock(status_code=200)
        good.json.return_value = {"done": True, "message": {"content": '{"steps":[]}'}}
        old = Mock(status_code=400, text="unsupported format")
        provider = OllamaProvider()
        with patch.object(provider, "is_available", return_value=True), patch(
            "brain.providers.ollama.requests.post", side_effect=[old, good]
        ) as post:
            self.assertEqual(provider.query_json("system", "command", AUTOMATION_SCHEMA), '{"steps":[]}')
        first, second = [call.kwargs["json"] for call in post.call_args_list]
        self.assertEqual(first["format"], AUTOMATION_SCHEMA)
        self.assertIn("temperature", first["options"])
        self.assertEqual(second["format"], "json")

    def test_ollama_stop_prevents_format_retry(self):
        from brain.providers.ollama import OllamaProvider

        stop = threading.Event()
        def reject_schema(*args, **kwargs):
            stop.set()
            return Mock(status_code=400, text="invalid format")
        provider = OllamaProvider()
        with command_scope(stop), patch.object(provider, "is_available", return_value=True), patch(
            "brain.providers.ollama.requests.post", side_effect=reject_schema
        ) as post, self.assertRaises(ProviderStopped):
            provider.query_json("system", "command", {})
        post.assert_called_once()
