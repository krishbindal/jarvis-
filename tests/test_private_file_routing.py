"""Keep local file commands separate from broad browser and provider matches."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from automation.planner import build_automation_plan
from core.app import JarvisApp
from core.command_control import command_scope
from core.command_router import route_command
from core.context_state import ContextState
from executor import system_executor as system
from utils.events import EventBus


class PrivateFileTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.inside, self.outside = base / "Inside", base / "Outside"
        self.inside.mkdir()
        self.outside.mkdir()
        self.enterContext(patch.multiple(system, SAFE_DIRECTORIES=[str(self.inside)], ALLOW_UNRESTRICTED_FS=False))
        self.app = JarvisApp.__new__(JarvisApp)
        self.app._events, self.app._context, self.app._interactions = EventBus(), ContextState(), Mock()
        self.results = []
        self.app._events.subscribe("command_result", self.results.append)
        self.enterContext(patch("core.app.save_interaction"))
        self.enterContext(patch("core.app.learn_from_interaction"))

    def test_command_worker_finds_real_file_without_browser_or_model(self):
        directory = self.inside / "Jarvis and Please"
        directory.mkdir()
        item = directory / "My  Report.txt"
        item.write_text("synthetic sample", encoding="utf-8")
        for verb in ("search file", "search for file", "find file"):
            command = f'Please {verb} "My  Report" in "{directory}"'
            with (patch("automation.planner._call_provider") as provider,
                  patch.object(self.app, "_run_automation_flow") as automation,
                  patch.object(self.app, "_run_agent_loop") as agent,
                  patch("core.action_registry._native_open") as default):
                self.assertEqual(build_automation_plan(command).steps, [])
                self.app._process_command_threaded({"text": command})
                self.assertEqual(self.results[-1]["exec_result"]["data"], [str(item)])
                default.assert_not_called()
                provider.assert_not_called()
                automation.assert_not_called()
                agent.assert_not_called()

    def test_exact_mutation_targets_and_incomplete_quotes(self):
        source = "C:/Jarvis/Please Keep/Trip and Family.txt"
        destination = "D:/Review/Send to Team.txt"
        cmd = f'Please copy file "{source}" to "{destination}"'
        step = route_command(cmd)
        self.assertEqual(step["extra"]["source"], source)
        self.assertEqual(step["target"], destination)
        self.assertEqual(route_command("delete file C:/Jarvis/Report.txt")["target"], "C:/Jarvis/Report.txt")
        for command in ['delete file "Unclosed', 'search file "Unclosed', "find file", "delete file"]:
            self.assertEqual(route_command(command)["action"], "clarify")

    def test_local_commands_do_not_request_automation_plan(self):
        with (patch.object(self.app, "_run_automation_flow") as automation,
              patch("core.app.execute_action", return_value={"success": False, "status": "approval_required"}) as tool):
            for command, action in [
                ("list files", "list_files"), ("delete file C:/Jarvis/Report.txt", "delete_file"),
                ("remind me in 5 minutes to check the build", "skill:reminder"),
            ]:
                self.app._process_command_threaded({"text": command})
                self.assertEqual(tool.call_args.args[0], action)
            automation.assert_not_called()

    def test_literal_search_only_visits_allowed_folders(self):
        public = self.inside / "Report[1].txt"
        public.touch()
        (self.inside / "Report1.txt").touch()
        (self.outside / "PrivateReport[1].txt").touch()
        self.assertEqual(system.search_file("report[1]")["data"], [str(public)])
        self.assertEqual(system.search_file("Report", str(self.outside))["status"], "invalid_folder")
        for query in ("", "*", "../", "a/b", "x?"):
            self.assertEqual(system.search_file(query)["status"], "invalid_request")

    def test_search_never_traverses_nested_folder_links(self):
        (self.outside / "hidden.txt").touch()
        try:
            (self.inside / "linked").symlink_to(self.outside, target_is_directory=True)
        except OSError:
            self.skipTest("Cannot create symbolic links on this host")
        self.assertEqual(system.search_file("hidden")["data"], [])

    def test_stop_and_scan_limits_never_claim_exhaustive_search(self):
        for i in range(4):
            (self.inside / f"report-{i}.txt").touch()
        with patch.object(system, "_SEARCH_ENTRIES", 1):
            result = system.search_file("report")
            self.assertEqual(result["status"], "partial")
            self.assertFalse(result["success"])
            self.assertEqual(len(result["data"]), 1)
        with patch.object(system, "_SEARCH_LIMIT", 2):
            self.assertEqual(len(system.search_file("report")["data"]), 2)
        stop = threading.Event()
        stop.set()
        with command_scope(stop):
            self.assertEqual(system.search_file("report")["status"], "cancelled")
