"""Permission at the point of use, regardless of how the skill is invoked."""
import json
import sys
import unittest
from unittest.mock import MagicMock, Mock, patch

from core.action_policy import get_action_approvals
from core.action_registry import execute_action
from skills import browser_agent, instagram_skill, reminder, research_skill


class SkillConsentTests(unittest.TestCase):
    def setUp(self):
        self.ask = self.enterContext(patch.object(get_action_approvals(), "request", return_value=False))
        self.browser = self.enterContext(patch("webbrowser.open"))
        self.launch = self.enterContext(patch("os.startfile", create=True))
        self.fetch = self.enterContext(patch("brain.researcher.requests.get"))
        self.timer = self.enterContext(patch("skills.reminder.threading.Timer"))
        self.api = Mock()
        self.enterContext(patch.dict(sys.modules, {"playwright.sync_api": self.api}))
        self.addCleanup(reminder.cancel_all_reminders)

    def test_denials_before_browser_research_application_or_timer(self):
        for module, text, detail in (
            (browser_agent, "go to example.org", "https://example.org"),
            (browser_agent, "read page example.org", "https://example.org"),
            (browser_agent, "search tea & coffee", "tea+%26+coffee"),
            (instagram_skill, "instagram for sample", "https://www.instagram.com/sample/"),
            (research_skill, "Ada Lovelace", "Ada Lovelace"),
            (reminder, "timer 2 minutes for read later", "read later"),
        ):
            action = "skill:" + module.SKILL_NAME
            with self.subTest(action=action, target=text):
                for result in (module.execute(text), execute_action(action, text, {"approved": True})):
                    self.assertEqual(result["status"], "approval_required", result)
                self.assertEqual(self.ask.call_count, 2)
                for call in self.ask.call_args_list:
                    self.assertEqual(call.args[0], action)
                    self.assertIn(detail, call.args[1].details)
                self.ask.reset_mock()
        for transport in (self.browser, self.launch, self.fetch, self.timer, self.api.sync_playwright):
            transport.assert_not_called()

    def test_timer_long_units_and_message_match_approved_payload(self):
        self.ask.return_value = True
        result = execute_action("skill:reminder", "timer 2 minutes for read later")
        self.assertTrue(result["success"])
        self.ask.assert_called_once()
        self.assertEqual(json.loads(self.ask.call_args.args[1].details),
                         {"message": "read later", "seconds": 120})
        self.assertEqual(self.timer.call_args.args[0], 120)
        self.assertEqual(self.timer.call_args.kwargs["args"][0], "read later")
        self.assertFalse(reminder.execute("timer " + "1" * 5000 + " hours")["success"])
        self.ask.assert_called_once()

    def test_wikipedia_topic_from_extra_is_disclosed(self):
        result = execute_action("skill:deep_research", "", {"topic": "private question"})
        self.assertEqual(result["status"], "approval_required")
        self.ask.assert_called_once()
        payload = json.loads(self.ask.call_args.args[1].details)
        self.assertEqual(payload["topic"], "private question")
        self.assertEqual(payload["endpoint"], "https://en.wikipedia.org/w/api.php")
        self.fetch.assert_not_called()

    def test_approved_read_does_not_misattribute_redirects(self):
        self.ask.return_value = True
        self.api.sync_playwright.return_value = context = MagicMock()
        page = context.__enter__.return_value.chromium.launch.return_value.new_page.return_value
        page.goto.return_value.status = 200
        page.url = "https://different.example/page"
        report = browser_agent.execute("read page https://example.org/page")
        self.assertEqual(report["status"], "destination_changed")
        page.inner_text.assert_not_called()

    def test_read_route_allows_one_document_and_never_follows_redirect(self):
        page = MagicMock()
        url = "https://example.org/doc"
        browser_agent._read_page(page, url)
        deny, one = page.route.call_args_list
        route = Mock()
        deny.args[1](route)
        route.abort.assert_called_once()
        self.assertEqual(one.kwargs, {"times": 1})
        route = Mock()
        route.request.frame = page.main_frame
        route.request.method = "GET"
        route.request.resource_type = "document"
        route.request.url = url
        route.fetch.return_value.status = 302
        one.args[1](route)
        route.fetch.assert_called_once_with(max_redirects=0, timeout=15000)
        self.assertEqual(route.fulfill.call_args.kwargs["status"], 409)
        route.fetch.return_value.dispose.assert_called_once()
        route.request.url = url + "/other"
        one.args[1](route)
        route.abort.assert_called_once()
        self.assertEqual(route.fetch.call_count, 1)
