"""The mechanic must never sweep system temp folders or terminate a hidden PID."""
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from core.action_policy import get_action_approvals
from core.action_registry import execute_action
from core.command_control import command_scope
from core.command_router import route_command
from skills import system_mechanic as mechanic


class MaintenanceConsentTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.downloads = self.root / "Downloads"
        self.downloads.mkdir()
        self.enterContext(patch("config.DOWNLOAD_DIR", str(self.downloads)))
        self.enterContext(patch("executor.system_executor.SAFE_DIRECTORIES", [str(self.downloads)]))
        self.enterContext(patch("executor.system_executor.ALLOW_UNRESTRICTED_FS", False))
        self.enterContext(patch.dict(os.environ, TEMP=str(self.root), LOCALAPPDATA=str(self.root)))
        self.ask = self.enterContext(patch.object(get_action_approvals(), "request", return_value=True))

    def fragment(self, name=".jarvis-abcdefgh.part"):
        path = self.downloads / name
        path.write_bytes(b"incomplete")
        old = time.time() - 90000
        os.utime(path, (old, old))
        return path

    def test_only_old_regular_fragment_can_be_deleted_after_specific_approval(self):
        keep = [self.fragment("other.part"), self.fragment(".jarvis-new.part"), self.fragment("report.docx")]
        temp = self.root / "Temp"
        temp.mkdir()
        keep.append(temp / "keep")
        keep.append(self.downloads / ".jarvis-ijklmnop.part")
        for item in keep[-2:]:
            item.write_text("preserve")
        folder = self.downloads / ".jarvis-00000000.part"
        folder.mkdir()
        remove = self.fragment()
        route = route_command("clear temporary files")
        result = execute_action(route["action"], route["target"])
        self.ask.assert_called_once_with("delete_file", {"File": str(remove)})
        self.assertTrue(result["success"], result)
        self.assertEqual(result["files_cleared"], 1)
        self.assertFalse(remove.exists())
        self.assertTrue(folder.is_dir())
        self.assertTrue(all(item.is_file() for item in keep))

    def test_deny_after_first_reports_partial_progress_and_stops(self):
        for i in range(3):
            self.fragment(f".jarvis-{i:08d}.part")
        self.ask.side_effect = [True, False]
        result = mechanic.SystemMechanic().perform_cleanup()
        self.assertFalse(result["success"])
        self.assertEqual(result["status"], "approval_required")
        self.assertEqual(result["files_cleared"], 1)
        self.assertEqual(len(list(self.downloads.iterdir())), 2)

    def test_stop_or_changed_file_blocks_deletion(self):
        path = self.fragment()
        stop = threading.Event()
        self.ask.side_effect = lambda *_: stop.set() or True
        with command_scope(stop):
            result = mechanic.execute("perform cleanup")
        self.assertEqual(result["status"], "cancelled")
        self.assertTrue(path.exists())
        self.ask.side_effect = lambda *_: bool(path.write_bytes(b"replacement"))
        self.assertEqual(mechanic.execute("run cleanup")["status"], "target_changed")
        self.assertEqual(path.read_bytes(), b"replacement")

    def test_hidden_operation_and_pid_are_denied(self):
        keep = self.fragment()
        with patch.object(mechanic.psutil, "Process") as process:
            for extra in ({"action": "cleanup"}, {"pid": 123}, {"approved": True}):
                result = execute_action("skill:system_mechanic", "system health summary", extra)
                self.assertEqual(result["status"], "invalid_request")
            self.assertEqual(mechanic.execute("fix unresponsive apps")["status"], "clarification_required")
            process.assert_not_called()
        self.ask.assert_not_called()
        self.assertTrue(keep.exists())

    def test_multiple_links_and_disallowed_root_are_skipped(self):
        keep = self.fragment()
        os.link(keep, self.root / "other")
        self.assertEqual(mechanic.execute("run system cleanup")["files_cleared"], 0)
        with patch("config.DOWNLOAD_DIR", str(self.root)):
            self.assertFalse(mechanic.execute("run system cleanup")["success"])
        self.ask.assert_not_called()
        self.assertTrue(keep.exists())

    def test_health_uses_current_drive_and_asks_once(self):
        result = execute_action("skill:system_mechanic", "system health summary")
        self.assertTrue(result["success"], result)
        self.ask.assert_called_once_with("skill:system_mechanic", "system health summary")
