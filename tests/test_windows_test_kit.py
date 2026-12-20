"""Check installation boundaries and device failure paths without accessing hardware."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import evaluate_microphone_stability as stability
from scripts import windows_test_kit as kit


class TestHardwareKit(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_existing_desktop_is_preserved_and_paths_are_quoted(self):
        desktop = self.root / "Desktop & files"
        desktop.mkdir()
        original = desktop / "JARVIS Hardware Test"
        original.mkdir()
        sentinel = original / "Read me.txt"
        sentinel.write_text("keep")
        new = kit.make_launchers(desktop, self.root / "1-2-3")
        self.assertNotEqual(new, original)
        self.assertEqual(sentinel.read_text(), "keep")
        self.assertTrue((new / "Results").is_dir())
        for file in ("Start tests.cmd", "Open JARVIS.cmd"):
            body = (new / file).read_text()
            self.assertIn('"%BASE%\\env\\Scripts\\python.exe"', body)
            self.assertIn('"%~dp0Results"', body)
            self.assertNotIn(str(self.root), body)

    def test_environment_excludes_opt_ins_keys_and_paths(self):
        with patch.dict(os.environ, {"JARVIS_ALLOW_CLOUD_STT": "1", "JARVIS_ENABLE_AUTONOMY": "1",
                                     "GROQ_API_KEY": "private", "EMAIL_PASS": "private",
                                     "PYTHONPATH": "private", "N8N_NOTIFY_TOKEN": "private"}):
            env = kit.safe_env(self.root)
        self.assertNotIn("private", env.values())
        self.assertEqual(env["JARVIS_ALLOW_CLOUD_STT"], "0")
        self.assertEqual(env["PYTHON_DOTENV_DISABLED"], "1")
        self.assertEqual(env["JARVIS_MODEL_MODE"], "local")
        self.assertEqual(env["JARVIS_LOCAL_PLANNER_TIMEOUT"], "12")
        self.assertEqual(env["WAKE_MODEL_NAME"], "")
        self.assertNotIn("JARVIS_ENABLE_AUTONOMY", env)

    def test_sources_are_present_and_exclude_state(self):
        root = Path(__file__).resolve().parents[1]
        paths = list(kit.sources(root))
        self.assertIn(Path("core/app.py"), paths)
        self.assertIn(Path("diagnostics/evidence.py"), paths)
        self.assertIn(Path("diagnostics/jarvis_master_check.py"), paths)
        self.assertIn(Path("executor/pdf_text_worker.py"), paths)
        self.assertIn(Path("scripts/evaluate_microphone.py"), paths)
        self.assertEqual([p for p in paths if p.suffix != ".py"], [
            Path("ui/styles.qss"), Path("third_party/openjarvis/LICENSE"), Path("third_party/openjarvis/README.md")
        ])
        self.assertTrue(all((root / p).is_file() for p in paths))
        self.assertFalse(any(p.parts[0] == "data" for p in paths))

    def test_corrupt_model_blocked_before_extraction(self):
        (self.root / "vendor").mkdir()
        (self.root / "vendor" / "model.zip").write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "checksum"):
            kit.install_model(self.root, self.root / "app")
        self.assertFalse((self.root / "app").exists())

    def test_no_device_and_decline_never_start_or_pass(self):
        import config
        for status in ("input_unavailable", "input_supported"):
            output = self.root / (status + ".json")
            with (patch.dict(os.environ), patch.object(config, "ALLOW_CLOUD_STT", False),
                  patch("scripts.evaluate_microphone.probe", return_value={"status": status}),
                  patch("builtins.input", return_value="no"), patch("voice.voice_input.VoiceListener.start") as start):
                self.assertEqual(stability.evaluate(output, 1), 2)
            start.assert_not_called()
            self.assertFalse(json.loads(output.read_text())["passed"])
            with patch.dict(os.environ), self.assertRaises(FileExistsError):
                stability.evaluate(output, 1)

    def test_simulated_soak_checks_continuity_and_shutdown(self):
        import config
        from voice import voice_input
        from types import SimpleNamespace
        for seconds, passed in ((60, True), (30, False), (70, False)):
            ticks = iter([0, 0, 60])
            listeners = []

            class Listener:
                def __init__(self, bus):
                    self.bus = bus
                    self._mic_status = "ready"
                    self._audio_worker = SimpleNamespace(is_alive=lambda: self._mic_status == "ready")
                    self._thread = None
                    self._dropped_frames = self._input_overflows = 0
                    listeners.append(self)
                    self.last_callback = 60

                def start(self):
                    self.bus.emit("voice_state", {"available": True})

                def stop(self):
                    self._mic_status = "stopped"

            output = self.root / f"{seconds}.json"
            def deliver(_):
                listeners[0].frames = 16000 * seconds

            clock = SimpleNamespace(monotonic=lambda: next(ticks), sleep=deliver)
            with (patch.dict(os.environ), patch.object(config, "ALLOW_CLOUD_STT", False),
                  patch("scripts.evaluate_microphone.probe", return_value={"status": "input_supported"}),
                  patch("builtins.input", return_value="YES"), patch.object(stability, "time", clock),
                  patch.object(voice_input, "VoiceListener", Listener)):
                self.assertEqual(stability.evaluate(output, 1), int(not passed))
            result = json.loads(output.read_text())
            self.assertTrue(result["threads_joined"])
            self.assertEqual(result["passed"], passed)

    def test_confirm_accepts_explicit_answers_only(self):
        for reply, expected in (("yes", True), (" Yes ", True), ("YES", True), ("y", True),
                                ("no", False), ("N", False), ("", None)):
            with self.subTest(reply=reply), patch("builtins.input", return_value=reply):
                self.assertIs(kit.confirm("Start?"), expected)
        with patch("builtins.input", side_effect=["yes please", "yesterday", "no"]) as ask:
            self.assertFalse(kit.confirm("Start?"))
            self.assertEqual(ask.call_count, 3)

    def test_decline_never_launches_or_writes_files(self):
        for reply in ("no", ""):
            with patch("builtins.input", return_value=reply), patch.object(kit.subprocess, "Popen") as start:
                self.assertEqual(kit.launch_dashboard(self.root, self.root / "Results"), 0)
                start.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_lowercase_yes_starts_real_child_and_detects_clean_close(self):
        (self.root / "main.py").write_text(
            "from pathlib import Path\nPath('started').touch()\nprint('Entering UI loop...')\n")
        with patch("builtins.input", return_value="yes"):
            self.assertEqual(kit.launch_dashboard(self.root, self.root / "Results"), 0)
        self.assertTrue((self.root / "started").exists())
        self.assertFalse((self.root / "Results").exists())

    def test_update_executes_new_code_in_existing_working_directory(self):
        source = self.root / "Update folder"
        source.mkdir()
        (self.root / "main.py").write_text("raise SystemExit(5)")
        (source / "main.py").write_text(
            "from pathlib import Path\nPath('updated').touch()\nprint('Entering UI loop...')\n")
        with patch("builtins.input", return_value="yes"):
            self.assertEqual(kit.launch_dashboard(self.root, self.root / "Results", source=source), 0)
        self.assertTrue((self.root / "updated").exists())

    def test_windows_uses_visible_platform_and_installed_voice_model(self):
        with (patch.object(kit.sys, "platform", "win32"),
              patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen", "QT_PLUGIN_PATH": "other"}),
              patch.object(kit.subprocess, "Popen") as start,
              patch("builtins.input", return_value="yes")):
            child = start.return_value.__enter__.return_value
            child.stdout = ["Entering UI loop..."]
            child.wait.return_value = 0
            self.assertEqual(kit.launch_dashboard(self.root, self.root / "Results"), 0)
        env = start.call_args.kwargs["env"]
        self.assertEqual(env["QT_QPA_PLATFORM"], "windows")
        self.assertNotIn("QT_PLUGIN_PATH", env)
        self.assertEqual(env["VOICE_MODEL_PATH"], str(self.root / "voice/model"))

    def test_failed_dashboard_produces_redacted_report_even_on_silent_exit(self):
        results = self.root / "Results"
        for text, code, issue in (("port 9999 is in use", 1, "port_busy"),
                                  ("QApplication created.", 2, "unexpected_exit"),
                                  ("", 0, "startup_unconfirmed")):
            (self.root / "main.py").write_text(f"print('private value {text}')\nraise SystemExit({code})\n")
            with patch("builtins.input", return_value="Yes"):
                self.assertEqual(kit.launch_dashboard(self.root, results), 1)
            saved = sorted(results.glob("startup-*.json"))[-1].read_text()
            self.assertNotIn("private", saved)
            self.assertEqual(json.loads(saved)["issue"], issue)
            self.assertEqual(json.loads(saved)["exit_code"], code)
        self.assertEqual(len(list(results.glob("startup-*.json"))), 3)
