"""Exercise public executor boundaries without affecting any real apps or power state."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from core.action_policy import ActionApprovalManager
from core.action_registry import execute_action
from core.command_control import command_scope
from executor import system_executor as system


class SystemConsentTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(system, "SAFE_DIRECTORIES", [str(self.root)]))
        self.request = self.enterContext(patch.object(ActionApprovalManager, "request", return_value=False))

    def test_direct_file_mutations_and_legacy_dispatch_require_consent(self):
        source = self.root / "notes.txt"
        dest = self.root / "archive.txt"
        for operation in (
            lambda: system.delete_file(str(source)),
            lambda: system.move_file(str(source), str(dest)),
            lambda: system.copy_file(str(source), str(dest)),
            lambda: system.rename_file(str(source), dest.name),
            lambda: system.create_folder("archive", str(self.root)),
            lambda: system.execute_file_command("delete_file", str(source), {"approved": True}),
        ):
            source.write_text("preserve this")
            result = operation()
            self.assertEqual(result["status"], "approval_required")
            self.assertEqual(source.read_text(), "preserve this")
            self.assertFalse(dest.exists())
            self.assertFalse((self.root / "archive").exists())
        self.assertEqual(self.request.call_count, 6)

    def test_file_replaced_while_dialog_open_is_not_deleted_copied_or_moved(self):
        source = self.root / "notes.txt"
        dest = self.root / "archive.txt"
        def switch(*_):
            replacement = self.root / "new.txt"
            replacement.write_text("unapproved")
            replacement.replace(source)
            return True
        self.request.side_effect = switch
        for action, target, extra in (
            ("delete_file", source, {}),
            ("move_file", dest, {"source": source}),
            ("copy_file", dest, {"source": source}),
            ("rename_file", source, {"new_name": dest.name}),
        ):
            source.write_text("original")
            result = execute_action(action, str(target), extra)
            self.assertEqual(result["status"], "target_changed", result)
            self.assertEqual(source.read_text(), "unapproved")
            self.assertFalse(dest.exists())

    def test_final_symlink_never_turns_into_a_deletion_of_its_target(self):
        source = self.root / "real.txt"
        source.write_text("not selected")
        alias = self.root / "alias.txt"
        try:
            alias.symlink_to(source)
        except OSError:
            self.skipTest("Symlink creation unavailable")
        self.request.return_value = True
        result = execute_action("delete_file", str(alias))
        self.assertFalse(result["success"])
        self.assertTrue(source.exists())
        self.assertTrue(alias.is_symlink())

    def test_one_dialog_per_call_shows_final_copy_destination(self):
        source = self.root / "notes.txt"
        source.write_text("copy")
        folder = self.root / "archive"
        folder.mkdir()
        self.request.return_value = True
        result = execute_action("copy_file", str(folder), {"source": str(source)})
        self.assertTrue(result["success"])
        self.request.assert_called_once_with("copy_file", {"Source": str(source), "Destination": str(folder / source.name)})

    def test_stop_while_copy_is_staged_prevents_publication(self):
        source = self.root / "original"
        dest = self.root / "copy"
        source.write_text("fixture")
        self.request.return_value = True
        stop = threading.Event()
        def stage(src, out):
            Path(out).write_bytes(Path(src).read_bytes())
            stop.set()
        with command_scope(stop), patch("executor.atomic_files.shutil.copy2", side_effect=stage):
            result = execute_action("copy_file", str(dest), {"source": str(source)})
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(list(self.root.iterdir()), [source])

    def test_native_termination_and_power_are_guarded_even_without_registry(self):
        with patch.object(system, "IS_WINDOWS", True), patch.object(system, "ctypes") as api, \
                patch.object(system.subprocess, "run") as run:
            for operation in (lambda: system.kill_process("notepad"), lambda: system.power_state("lock"),
                              lambda: system.power_state("sleep"), lambda: system.execute_file_command(
                                  "kill_process", "notepad", {"confirmed": True})):
                self.assertEqual(operation()["status"], "approval_required")
            run.assert_not_called()
            self.assertFalse(api.windll.mock_calls)

    def test_windows_close_never_forces_or_expands_to_child_processes(self):
        self.request.return_value = True
        with (
            patch.object(system, "IS_WINDOWS", True),
            patch.object(system, "_windows_system_directory", return_value=self.root),
            patch.object(system.subprocess, "run") as run,
        ):
            run.return_value.returncode = 0
            result = execute_action("kill_process", "notepad.exe")
            self.assertTrue(result["success"])
            self.request.assert_called_once()
            self.assertEqual(run.call_args.args[0], [str(self.root / "taskkill.exe"), "/IM", "notepad.exe"])
            self.assertGreater(run.call_args.kwargs["timeout"], 0)
            self.assertNotIn("have terminated", result["message"])
            run.reset_mock()
            run.side_effect = system.subprocess.TimeoutExpired("taskkill", 10)
            self.assertEqual(system.kill_process("notepad")["status"], "timeout")
            run.assert_called_once()
