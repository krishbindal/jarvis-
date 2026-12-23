"""Exercise worker-to-Qt confirmation and dismissal with real offscreen widgets."""
import importlib.util
import json
import os
from pathlib import Path
from queue import Queue
import tempfile
import threading
import time
import unittest
import wave
from unittest.mock import Mock, patch

from core.action_policy import get_action_approvals
from utils.events import EventBus


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "requires Qt")
class ApprovalDialogTests(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from ui.main_window import JarvisWindow

        self.app = QApplication.instance() or QApplication([])
        self.app.setQuitOnLastWindowClosed(False)
        self.bus = EventBus()
        self.manager = get_action_approvals()
        self.manager.configure(self.bus)
        self.window = JarvisWindow(self.bus)
        self.decisions = []
        self.workers = []

    def tearDown(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        self.window.close()
        for worker in self.workers:
            worker.join(timeout=2)
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.manager.configure(None)

    def wait_for(self, condition):
        deadline = time.monotonic() + 3
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(condition())

    def request(self, operation=None):
        if operation is None:
            operation = lambda: self.manager.request("delete_file", "fixture.txt")
        worker = threading.Thread(target=lambda: self.decisions.append(operation()))
        self.workers.append(worker)
        worker.start()
        self.wait_for(lambda: bool(self.window._approval_boxes))
        return next(iter(self.window._approval_boxes.values()))

    def test_generated_python_needs_fresh_source_approval(self):
        from PySide6.QtWidgets import QMessageBox
        from core.action_registry import execute_action
        from skills import system_agent

        source = "# <b>untrusted</b>\n" + "# comment\n" * 30 + "print(42)"
        with (
            patch.multiple(system_agent, ALLOW_CODE_EXECUTION=True, ALLOW_MODEL_CODE_EXECUTION=True),
            patch("config.ALLOW_CODE_EXECUTION", True),
            patch.object(system_agent, "_generate_code", return_value=source) as provider,
            patch("subprocess.Popen") as launch,
        ):
            first = self.request(lambda: execute_action("skill:system_agent", "calculate"))
            self.assertIn("calculate", first.detailedText())
            provider.assert_not_called()
            first.button(QMessageBox.StandardButton.Yes).click()
            self.wait_for(lambda: bool(self.window._approval_boxes))
            second = next(iter(self.window._approval_boxes.values()))
            self.assertIn("execute_python", second.text())
            self.assertEqual(second.detailedText(), source)
            second.button(QMessageBox.StandardButton.No).click()
            self.wait_for(lambda: self.decisions)
            self.assertEqual(self.decisions[0]["status"], "approval_required")
            launch.assert_not_called()

    def test_approved_python_runs_once_with_displayed_text(self):
        from PySide6.QtWidgets import QMessageBox
        from core.action_registry import execute_action

        with patch("config.ALLOW_CODE_EXECUTION", True):
            box = self.request(lambda: execute_action("execute_python", "n = 21\r\nprint(n*2)"))
            self.assertEqual(box.detailedText(), "n = 21\nprint(n*2)")
            box.button(QMessageBox.StandardButton.Yes).click()
            self.wait_for(lambda: self.decisions)
            self.assertEqual(self.decisions[0]["output"], "42")

    def test_webhook_dialog_shows_exact_outgoing_data_and_hides_url_secrets(self):
        from PySide6.QtWidgets import QMessageBox
        from core.action_registry import execute_action
        from executor import n8n_executor
        from tests.test_n8n_executor_evidence import FakeResponse

        text = "untrusted\n" + "x" * 400 + "end"
        with patch.object(n8n_executor.config, "N8N_WEBHOOK_URL", "https://example.org/private-path"), patch.object(
            n8n_executor.requests, "post", return_value=FakeResponse(202)
        ) as post:
            for index, choice in enumerate((QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes), 1):
                box = self.request(lambda: execute_action("trigger_n8n", "news", {"query": text}))
                self.assertIn("https://example.org", box.text())
                self.assertNotIn("private-path", box.text() + box.detailedText())
                self.assertIn(json.dumps(text), box.detailedText())
                post.assert_not_called()
                box.button(choice).click()
                self.wait_for(lambda: len(self.decisions) == index)
            self.assertEqual([r["success"] for r in self.decisions], [False, True])
            post.assert_called_once()
            self.assertEqual(json.loads(post.call_args.kwargs["data"])["data"], {"query": text})

    def test_clipboard_dialog_previews_exact_excerpt_before_upload(self):
        from PySide6.QtWidgets import QMessageBox
        from triggers import clipboard_monitor as clipboard

        item = "A synthetic research note. " * 50
        monitor = clipboard.ClipboardMonitor(self.bus)
        with patch.multiple(clipboard, ENABLE_CLIPBOARD_MONITOR=True,
                            ALLOW_CLOUD_CLIPBOARD=True, REMEMBER_CLIPBOARD=False), patch.object(
            clipboard, "query_ai", return_value="A summary."
        ) as provider:
            for index, choice in enumerate((QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes), 1):
                box = self.request(lambda: monitor._analyze(item))
                self.assertIn("configured AI providers", box.text())
                self.assertIn(json.dumps(item[:1000]), box.detailedText())
                provider.assert_not_called()
                box.button(choice).click()
                self.wait_for(lambda: len(self.decisions) == index)
            provider.assert_called_once()
            self.assertEqual(provider.call_args.args[0], item[:1000])

    def test_windows_control_approval_shows_real_name_and_id(self):
        from contextlib import nullcontext
        import sys
        from PySide6.QtWidgets import QMessageBox
        from core.action_registry import execute_action
        from executor.keyboard_focus import Window
        from tests.windows_ui_fixture import Control

        button = Control("Save and Close", control_id="btnSave1")
        automation = Mock()
        automation.UIAutomationInitializerInThread.side_effect = nullcontext
        automation.PatternId.InvokePattern = 10000
        automation.ControlFromHandle.return_value = Control("Editor", button)
        automation.ControlsAreSame.return_value = True
        focus = Mock()
        focus.current.return_value = Window(23, 42)
        focus.describe.return_value = ("Editor", False)
        with patch.dict(sys.modules, uiautomation=automation), patch(
            "executor.windows_ui.keyboard_focus", return_value=nullcontext(focus)
        ):
            for number, choice in enumerate((QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes), 1):
                box = self.request(lambda: execute_action("click_element", "btnSave1"))
                self.assertIn("Save and Close", box.text())
                self.assertIn("btnSave1", box.text())
                self.assertIn("Editor (0x17)", box.text())
                button.pattern.Invoke.assert_not_called()
                box.button(choice).click()
                self.wait_for(lambda: len(self.decisions) == number)
            self.assertEqual([d["status"] for d in self.decisions], ["approval_required", "submitted"])
            button.pattern.Invoke.assert_called_once()

    def test_pointer_approval_shows_actual_point_and_window(self):
        from PySide6.QtWidgets import QMessageBox
        from core.app import JarvisApp
        from tests.keyboard_fixture import stable_keyboard_focus

        with stable_keyboard_focus(), patch("executor.agent_tools.get_desktop_input") as backend:
            mouse = backend.return_value
            mouse.position.return_value = (110, 120)
            for number, button in enumerate((QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes), 1):
                box = self.request(lambda: JarvisApp._execute_tool_step(object(), "click", "Unverified label"))
                self.assertIn("(110, 120)", box.text())
                self.assertIn("Fixture (0x17)", box.text())
                self.assertNotIn("Unverified label", box.text())
                mouse.click.assert_not_called()
                box.button(button).click()
                self.wait_for(lambda: len(self.decisions) == number)
            self.assertEqual([d["status"] for d in self.decisions], ["approval_required", "success"])
            mouse.click.assert_called_once_with(110, 120)
            self.assertNotIn("Unverified label", self.decisions[-1]["message"])

    def test_resolved_start_menu_link_shows_full_path_and_obeys_denial(self):
        from PySide6.QtWidgets import QMessageBox
        from executor import system_executor as system

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(system, "IS_WINDOWS", True),
            patch.object(system, "_program_directories", return_value=[Path(folder)]),
            patch.object(system, "_native_open") as launch,
        ):
            directory = Path(folder).resolve() / ("long-folder-" + "x" * 65)
            directory.mkdir()
            shortcut = directory / "Photo Editor.lnk"
            shortcut.write_text("test fixture")
            box = self.request(lambda: system.open_app("Photo Editor"))
            self.assertIn("open_executable", box.text())
            self.assertIn(json.dumps(str(shortcut)), box.detailedText())
            launch.assert_not_called()
            box.button(QMessageBox.StandardButton.No).click()
            self.wait_for(lambda: bool(self.decisions))
            self.assertEqual(self.decisions[0]["status"], "approval_required")
            launch.assert_not_called()

    def test_pdf_approval_previews_exact_range_and_denial_blocks_worker(self):
        from PySide6.QtWidgets import QMessageBox
        from core.action_registry import execute_action

        with tempfile.TemporaryDirectory() as folder, patch("executor.conversion_executor._document") as read:
            source = Path(folder).resolve() / "Notes and receipts.pdf"
            source.touch()
            box = self.request(lambda: execute_action("convert_to_txt", str(source), {"pages": "1,3-5"}))
            self.assertIn('Pages: "1,3-5"', box.text())
            self.assertIn('Format: "TXT"', box.text())
            self.assertTrue(str(source) in box.text() or json.dumps(str(source)) in box.detailedText())
            box.button(QMessageBox.StandardButton.No).click()
            self.wait_for(lambda: bool(self.decisions))
            self.assertEqual(self.decisions[0]["status"], "approval_required")
            read.assert_not_called()
            self.assertEqual(list(source.parent.iterdir()), [source])

    def test_real_buttons_gate_deletion_of_a_temporary_file(self):
        from PySide6.QtWidgets import QMessageBox
        from core.action_registry import execute_action

        with tempfile.TemporaryDirectory() as folder, patch(
            "executor.system_executor.SAFE_DIRECTORIES", [folder]
        ):
            fixture = Path(folder, "fixture.txt")
            fixture.write_text("local acceptance fixture", encoding="utf-8")

            def delete_fixture():
                return execute_action("delete_file", str(fixture))

            for number, (button, expected) in enumerate([
                (QMessageBox.StandardButton.No, False), (QMessageBox.StandardButton.Yes, True),
            ], start=1):
                box = self.request(delete_fixture)
                self.assertTrue(str(fixture) in box.text() or json.dumps(str(fixture)) in box.detailedText())
                self.assertEqual(box.defaultButton(), box.button(QMessageBox.StandardButton.No))
                self.assertTrue(fixture.is_file())
                box.button(button).click()
                self.wait_for(lambda: len(self.decisions) == number)
                self.assertIs(self.decisions[-1]["success"], expected)
                self.assertIs(fixture.exists(), not expected)

    def test_copy_dialog_binds_both_full_paths_to_the_decision(self):
        from PySide6.QtWidgets import QMessageBox
        from core.action_registry import execute_action

        with tempfile.TemporaryDirectory() as folder, patch("executor.system_executor.SAFE_DIRECTORIES", [folder]):
            root = Path(folder)
            first = root / ("source-" + "a" * 86 + ".txt")
            second = root / "different-source.txt"
            destination = root / "copy.txt"
            first.write_text("approved", encoding="utf-8")
            second.write_text("different", encoding="utf-8")
            for button in (QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes):
                args = {"source": first}
                box = self.request(lambda: execute_action("copy_file", destination, args))
                self.assertIn("Source:", box.text())
                self.assertIn("Destination:", box.text())
                self.assertIn(first.name, box.detailedText())
                self.assertIn(destination.name, box.detailedText())
                args["source"] = second
                box.button(button).click()
                expected = button == QMessageBox.StandardButton.Yes
                self.wait_for(lambda: len(self.decisions) == (2 if expected else 1))
                self.assertEqual(self.decisions[-1]["success"], expected)
                self.assertEqual(destination.exists(), expected)
            self.assertEqual(destination.read_text(encoding="utf-8"), "approved")

    def test_create_and_move_dialogs_identify_the_requested_directory(self):
        from PySide6.QtWidgets import QMessageBox
        from core.action_registry import execute_action

        with tempfile.TemporaryDirectory() as folder, patch("executor.system_executor.SAFE_DIRECTORIES", [folder]):
            root = Path(folder)
            source = root / "source.txt"
            source.write_text("move fixture", encoding="utf-8")
            box = self.request(lambda: execute_action("create_folder", "archive"))
            self.assertIn('Folder name: "archive"', box.text())
            self.assertTrue(folder in box.text() or json.dumps(folder) in box.detailedText())
            box.button(QMessageBox.StandardButton.Yes).click()
            self.wait_for(lambda: len(self.decisions) == 1)
            destination = root / "archive"
            self.assertTrue(destination.is_dir())
            box = self.request(lambda: execute_action("move_file", destination, {"source": source}))
            self.assertIn("source.txt", box.text())
            self.assertIn("archive", box.text())
            box.button(QMessageBox.StandardButton.Yes).click()
            self.wait_for(lambda: len(self.decisions) == 2)
            self.assertFalse(source.exists())
            self.assertEqual((destination / source.name).read_text(encoding="utf-8"), "move fixture")

    def test_rename_dialog_shows_old_and_new_names_before_action(self):
        from PySide6.QtWidgets import QMessageBox
        from core.action_registry import execute_action

        with tempfile.TemporaryDirectory() as folder, patch("executor.system_executor.SAFE_DIRECTORIES", [folder]):
            source = Path(folder, "draft.txt")
            source.write_text("local fixture", encoding="utf-8")
            box = self.request(lambda: execute_action("rename_file", source, {"new_name": "final.txt"}))
            self.assertIn("draft.txt", box.text())
            self.assertIn('New name: "final.txt"', box.text())
            box.button(QMessageBox.StandardButton.Yes).click()
            self.wait_for(lambda: len(self.decisions) == 1)
            self.assertTrue(self.decisions[0]["success"])
            self.assertFalse(source.exists())
            self.assertEqual(Path(folder, "final.txt").read_text(encoding="utf-8"), "local fixture")

    @unittest.skipUnless(os.getenv("JARVIS_VOICE_FIXTURE_DIR"), "requires two speech WAV fixtures and Vosk model")
    def test_offline_spoken_close_reply_reaches_denied_confirmation(self):
        from PySide6.QtWidgets import QMessageBox
        from core.app import JarvisApp
        from core.context_state import ContextState
        from core.command_control import CommandGate
        from core.action_registry import ACTION_REGISTRY
        from voice.voice_input import VoiceListener

        directory = Path(os.environ["JARVIS_VOICE_FIXTURE_DIR"])
        controller = JarvisApp.__new__(JarvisApp)
        controller._events = self.bus
        controller._context = ContextState()
        controller._command_gate = CommandGate()
        controller._interactions = Mock()
        transcripts = Queue()
        self.bus.subscribe("command_received", transcripts.put)
        results = []
        self.bus.subscribe("command_result", results.append)
        listener = VoiceListener(self.bus, pending_question=controller._context.voice_question_number)
        self.assertIsNotNone(listener.rec, "Set VOICE_MODEL_PATH to the Vosk model directory")

        def deliver(name, expected):
            self.bus.emit("jarvis_wake", {"source": "app_internal"})
            self.assertTrue(listener._listening_for_command)
            with wave.open(str(directory / name), "rb") as wav:
                self.assertEqual((wav.getframerate(), wav.getnchannels(), wav.getsampwidth()), (16000, 1, 2))
                while listener._listening_for_command and (frame := wav.readframes(1280)):
                    listener._process_audio(frame)
            payload = transcripts.get(timeout=3)
            # Only the expected fixture is permitted to enter the command worker.
            self.assertEqual(payload["text"], expected)
            controller._handle_command(payload)

        kill = Mock()
        finished = Queue()
        finish_command = controller._command_gate.finish

        def record_exit(active):
            finish_command(active)
            finished.put(True)

        with (
            patch.object(controller._command_gate, "finish", side_effect=record_exit),
            patch("config.ALLOW_CLOUD_STT", False),
            patch.dict(ACTION_REGISTRY, {"kill_process": kill}),
            patch("core.app.save_interaction"), patch("core.app.learn_from_interaction"),
        ):
            deliver("close.wav", "close that program")
            self.wait_for(lambda: len(results) == 1)
            self.assertTrue(finished.get(timeout=2))
            self.assertEqual(results[0]["status"], "clarification_required")
            self.assertFalse(self.window._approval_boxes)
            # TALK is a manual wake. A silent clarification must allow an immediate reply.
            deliver("calculator.wav", "calculator")
            self.wait_for(lambda: bool(self.window._approval_boxes))
            box = next(iter(self.window._approval_boxes.values()))
            self.assertIn("kill_process", box.text())
            self.assertIn("Target: calc", box.text())
            box.button(QMessageBox.StandardButton.No).click()
            self.wait_for(lambda: len(results) == 2)
            self.assertEqual(results[1]["status"], "approval_required")
            self.assertFalse(results[1]["success"])
            kill.assert_not_called()
            self.assertTrue(finished.get(timeout=2))

    def test_stop_button_cancels_command_and_blocks_new_approval_requests(self):
        from PySide6.QtWidgets import QPushButton
        from core.app import JarvisApp
        from core.command_control import CommandGate, command_scope
        from core.context_state import ContextState
        from core.action_policy import check_action

        controller = JarvisApp.__new__(JarvisApp)
        controller._command_gate = CommandGate()
        controller._context = ContextState()
        self.bus.subscribe("interrupt_autonomy", controller._interrupt_active_command)
        active = controller._command_gate.begin()
        requests = []
        self.bus.subscribe("action_approval_requested", requests.append)

        def request_pair():
            with command_scope(active):
                return [check_action("delete_file", "fixture.txt") for _ in range(2)]

        self.request(request_pair)
        self.window.findChild(QPushButton, "StopAction").click()
        self.wait_for(lambda: self.decisions and not self.window._approval_boxes)
        self.assertTrue(active.is_set())
        self.assertEqual(len(requests), 1)
        self.assertEqual([r["status"] for r in self.decisions[0]], ["cancelled", "cancelled"])
        controller._command_gate.finish(active)

    def test_expiration_dismisses_visible_dialog(self):
        with patch("core.action_policy.APPROVAL_TIMEOUT_S", 0.5):
            self.request()
            self.wait_for(lambda: self.decisions and not self.window._approval_boxes)
        self.assertEqual(self.decisions, [False])

    def test_window_close_denies_pending_request(self):
        self.request()
        self.window.close()
        self.wait_for(lambda: bool(self.decisions))
        self.assertEqual(self.decisions, [False])
        self.assertFalse(self.window._approval_boxes)
