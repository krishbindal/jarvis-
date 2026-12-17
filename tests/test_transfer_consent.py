"""Literal requests, transfer approvals and evidence of new files."""
from pathlib import Path
import shutil
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch
import wave

from automation.executor import _execute_step
from automation.plan import AutomationStep
from core.action_policy import get_action_approvals
from core.action_registry import execute_action
from core.app import JarvisApp
from core.command_control import command_scope
from core.command_router import route_command
from core.context_state import ContextState
from executor import download_executor as downloads, conversion_executor as conversion
from tests.test_download_safety import FakeResponse
from utils.events import EventBus


class TransferTests(unittest.TestCase):
    url = "https://example.org/Please/Jarvis/Paper.pdf?Token=Aa=B"
    video = "https://youtu.be/AbC123"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(downloads, "DEFAULT_DOWNLOAD_DIR", self.root))
        self.dns = self.enterContext(patch.object(downloads, "_is_public_host", return_value=True))
        self.get = self.enterContext(patch.object(downloads.requests, "get"))
        self.video_engine = self.enterContext(patch.object(downloads.yt_dlp, "YoutubeDL"))
        self.ask = self.enterContext(patch.object(get_action_approvals(), "request", return_value=True))

    def test_no_dns_or_transport_before_consent(self):
        self.ask.return_value = False
        for result in (downloads.download_file(self.url), downloads.download_video(self.video),
                       execute_action("download_file", self.url, {"approved": True}),
                       _execute_step(AutomationStep(action="download", target=self.video))):
            self.assertEqual(result["status"], "approval_required")
        self.dns.assert_not_called()
        self.get.assert_not_called()
        self.video_engine.assert_not_called()

    def test_direct_and_routed_conversion_refusal_precedes_read(self):
        self.ask.return_value = False
        source = self.root / "Photo 1.png"
        source.touch()
        with patch.object(conversion.Image, "open") as read, patch.object(conversion.subprocess, "run") as run:
            for action in ("convert_to_mp3", "convert_to_pdf"):
                for result in (execute_action(action, str(source)), conversion.execute_conversion(action, str(source))):
                    self.assertEqual(result["status"], "approval_required")
            read.assert_not_called()
            run.assert_not_called()

    def test_transfer_case_and_connectors_survive_parsing(self):
        for verb in ("download", "download file", "download file from", "download from"):
            result = route_command(f'Please {verb} "{self.url}"')
            self.assertEqual((result["action"], result["target"]), ("download_file", self.url))
        self.assertEqual(route_command("download YouTube video " + self.video)["action"], "download_video")
        result = route_command('Convert "Jarvis and Me.png" to PDF then open notepad')
        self.assertEqual((result[0]["action"], result[0]["target"]), ("convert_to_pdf", "Jarvis and Me.png"))
        self.assertEqual(result[1]["action"], "open_app")

    def test_follow_up_uses_exact_address_once_without_planner(self):
        app = JarvisApp.__new__(JarvisApp)
        app._context, app._interactions, app._events = ContextState(), Mock(), EventBus()
        answers = []
        app._events.subscribe("command_result", answers.append)
        self.get.return_value = FakeResponse(chunks=[b"hello"])
        with (
            patch("core.app.save_interaction"), patch("core.app.learn_from_interaction"),
            patch.object(app, "_run_agent_loop") as agent, patch.object(app, "_run_automation_flow") as planner,
        ):
            app._process_command_threaded({"text": "download file", "source": "text"})
            self.assertEqual(answers[-1]["status"], "clarification_required")
            self.ask.assert_not_called()
            app._process_command_threaded({"text": self.url, "source": "text"})
            self.assertTrue(answers[-1]["success"], answers[-1])
        agent.assert_not_called()
        planner.assert_not_called()
        self.ask.assert_called_once()
        self.assertEqual(self.ask.call_args.args[1]["URL"], self.url)
        self.assertEqual(self.get.call_args.args[0], self.url)
        self.assertEqual((self.root / "Paper.pdf").read_bytes(), b"hello")
        self.assertIsNone(app._context.take_target_question("text"))

    def test_new_location_requires_fresh_consent_before_resolution(self):
        self.ask.side_effect = [True, False]
        self.get.return_value = FakeResponse(302, {"Location": "https://other.example/file"})
        result = downloads.download_file(self.url)
        self.assertEqual(result["status"], "approval_required")
        self.dns.assert_called_once()
        self.get.assert_called_once()
        self.assertEqual(self.ask.call_args.args[1]["Redirect"], "https://other.example/file")

    def test_no_partial_empty_or_stopped_download_published(self):
        stop = Event()

        def chunks():
            yield b"part one"
            stop.set()

        with command_scope(stop):
            for response in (FakeResponse(206, chunks=[b"part"]), FakeResponse(200),
                             FakeResponse(200, {"Content-Length": "99"}, [b"short"]),
                             FakeResponse(200, chunks=chunks())):
                self.get.return_value = response
                result = downloads.download_file(self.url)
                self.assertFalse(result["success"])
                self.assertFalse(list(self.root.iterdir()))
            self.assertEqual(result["status"], "cancelled")

    def test_video_must_come_from_new_staging_directory(self):
        old = self.root / "Clip.mp4"
        old.write_bytes(b"old")
        client = self.video_engine.return_value.__enter__.return_value
        client.extract_info.return_value = {}
        client.prepare_filename.return_value = str(old)
        self.assertFalse(downloads.download_video(self.video)["success"])

        def staged_file(_):
            options = self.video_engine.call_args.args[0]
            path = Path(options["outtmpl"]).parent / "Clip.mp4"
            path.write_bytes(b"new")
            return str(path)

        client.prepare_filename.side_effect = staged_file
        result = downloads.download_video(self.video)
        self.assertTrue(result["success"], result)
        self.assertEqual(Path(result["path"]).read_bytes(), b"new")
        self.assertEqual(old.read_bytes(), b"old")
        self.assertEqual(len(list(self.root.iterdir())), 2)

    @unittest.skipUnless(shutil.which("ffmpeg"), "optional FFmpeg installation")
    def test_real_local_mp3_conversion(self):
        path = self.root / "Source.wav"
        with wave.open(str(path), "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", ""))
            audio.writeframes(bytes(16000))
        result = execute_action("convert_to_mp3", str(path))
        self.assertTrue(result["success"], result)
        self.assertGreater(Path(result["path"]).stat().st_size, 0)
        self.ask.assert_called_once()
