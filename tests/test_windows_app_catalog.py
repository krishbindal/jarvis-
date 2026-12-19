"""Exercise the installed-app path without invoking Windows or a real browser."""
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch

from core.app import JarvisApp
from core.context_state import ContextState
from executor import windows_apps, system_executor
from utils.events import EventBus


class RegisteredAppsTests(TestCase):
    def setUp(self):
        self.enterContext(patch.object(system_executor, "IS_WINDOWS", True))
        self.shortcuts = self.enterContext(patch.object(system_executor, "_find_shortcuts", return_value=set()))
        self.desktop = self.enterContext(patch.object(system_executor, "_desktop_shortcuts", return_value=set()))
        self.native = self.enterContext(patch.object(system_executor, "_native_open"))
        self.browser = self.enterContext(patch("webbrowser.open", return_value=True))
        self.approve = self.enterContext(patch("core.action_policy.ActionApprovalManager.request", return_value=True))
        self.item = Mock(Name="Instagram", Path="Example.Instagram_0123456789abc!App")
        self.folder = Mock()
        self.folder.Items.return_value = [self.item]
        self.lookup = self.enterContext(patch.object(system_executor, "open_registered_app",
            side_effect=lambda name: windows_apps._launch(self.folder, name)))

    def test_windows_shell_adapter_and_default_verb(self):
        import sys
        com, client = Mock(), Mock()
        client.Dispatch.return_value.NameSpace.return_value = self.folder
        with patch.dict(sys.modules, {"pythoncom": com, "win32com.client": client}):
            result = windows_apps.open_registered_app("Instagram")
        self.assertEqual(result["status"], "app_launch_requested")
        client.Dispatch.assert_called_once_with("Shell.Application")
        client.Dispatch.return_value.NameSpace.assert_called_once_with("shell:AppsFolder")
        self.item.InvokeVerb.assert_called_once_with()
        com.CoUninitialize.assert_called_once_with()

    def test_real_worker_resolves_installed_app_without_browser_or_planner(self):
        app = JarvisApp.__new__(JarvisApp)
        app._context, app._interactions, app._events = ContextState(), Mock(), EventBus()
        answers = []
        app._events.subscribe("command_result", answers.append)
        with (patch("core.app.save_interaction"), patch("core.app.learn_from_interaction"),
              patch.object(app, "_run_automation_flow") as planner):
            app._process_command_threaded({"text": "OPEN INSTAGRAM", "source": "text"})
        self.assertEqual(answers[-1]["status"], "app_launch_requested", answers)
        planner.assert_not_called()
        self.assertEqual(self.approve.call_args.args[1]["Windows app ID"], self.item.Path)
        self.item.InvokeVerb.assert_called_once_with()
        self.shortcuts.assert_not_called()
        self.browser.assert_not_called()
        self.native.assert_not_called()

    def test_observed_instagram_replaces_stale_context_only_after_matching_id(self):
        from executor import launch_evidence
        from executor.keyboard_focus import Window
        app = JarvisApp.__new__(JarvisApp)
        app._context, app._interactions, app._events = ContextState(), Mock(), EventBus()
        app._context.update_after_action("open_app", "notepad", {}, {"success": True})
        answers = []
        app._events.subscribe("command_result", answers.append)
        with (patch("core.app.save_interaction"), patch("core.app.learn_from_interaction"),
              patch.object(launch_evidence, "sys", Mock(platform="win32")),
              patch.object(launch_evidence, "_matching_window", return_value=Window(5, 18)) as observe):
            app._process_command_threaded({"text": "Open Instagram", "source": "text"})
        self.assertEqual(answers[-1]["status"], "app_window_observed", answers)
        self.assertEqual(app._context.current_app, "instagram")
        self.assertEqual(observe.call_count, 2)
        observe.assert_called_with(self.item.Path, None)
        self.item.InvokeVerb.assert_called_once_with()
        self.browser.assert_not_called()

    def test_no_browser_on_missing_or_ambiguous_or_unsafe_app(self):
        for matches in ([], [Mock(Name="Instagram Beta", Path=self.item.Path)],
                        [Mock(Name="Instagram", Path="shell:malformed")],
                        [self.item, Mock(Name="Instagram", Path="Other_0123456789abc!App")]):
            self.folder.Items.return_value = matches
            result = system_executor.open_app("insta app")
            self.assertEqual(result["status"], "clarification_required")
        self.approve.assert_not_called()
        self.native.assert_not_called()
        self.browser.assert_not_called()

    def test_denial_and_identity_change_do_not_fall_through(self):
        self.approve.return_value = False
        self.assertEqual(system_executor.open_app("instagram")["status"], "approval_required")
        self.approve.return_value = True
        self.folder.Items.side_effect = [[self.item], []]
        self.assertEqual(system_executor.open_app("instagram on desktop")["status"], "target_changed")
        self.item.InvokeVerb.assert_not_called()
        self.browser.assert_not_called()
        self.shortcuts.assert_not_called()

    def test_desktop_link_and_explicit_chrome_do_not_use_default_browser(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        link = root / "Instagram.lnk"
        link.write_bytes(b"fixture")
        self.folder.Items.return_value = []
        self.desktop.return_value = {link}
        self.assertTrue(system_executor.open_app("instagram")["success"])
        self.native.assert_called_once_with(str(link))
        chrome = root / "chrome.exe"
        chrome.touch()
        with (patch("skills.instagram_skill._chrome_path", return_value=chrome),
              patch("skills.instagram_skill.subprocess.Popen") as launch):
            self.assertTrue(system_executor.open_app("instagram in chrome")["success"])
            launch.assert_called_once_with([str(chrome), "https://www.instagram.com/"])
        self.browser.assert_not_called()

    def test_exact_shortcut_and_explicit_website_are_separate(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        link = root / "Instagram.lnk"
        link.write_bytes(b"fixture")
        self.folder.Items.return_value = []
        self.shortcuts.return_value = {link}
        self.assertEqual(system_executor.open_app("insta")["status"], "app_launch_requested")
        self.native.assert_called_once_with(str(link))
        self.browser.assert_not_called()
        self.assertEqual(system_executor.open_app("instagram website")["status"], "browser_open_requested")
        self.browser.assert_called_once_with("https://www.instagram.com/")
        self.lookup.assert_called_once()
