"""Checks on speech provider selection, data handling and process cancellation."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from voice import local_speech, tts_engine


class LocalSpeechTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.engine = tts_engine.TTSEngine()
        self.addCleanup(self.engine.close)
        self.edge = self.enterContext(patch.object(tts_engine, "edge_tts", MagicMock()))
        self.enterContext(patch.object(tts_engine, "_EDGE_AVAILABLE", True))
        self.mp3 = str(self.folder / "speech.mp3")
        self.wav = str(self.folder / "speech.wav")

    async def test_local_failure_never_sends_text_to_edge_without_consent(self):
        with (
            patch.object(tts_engine.config, "ALLOW_CLOUD_TTS", False),
            patch.object(tts_engine.config, "ALLOW_CLOUD_STT", True),
            patch.object(tts_engine, "synthesize_local", side_effect=OSError("no voice")) as local,
        ):
            with self.assertRaises(OSError):
                await self.engine._synthesize("private test reply", self.mp3)
        local.assert_awaited_once_with("private test reply", self.folder)
        self.edge.Communicate.assert_not_called()

    async def test_opted_in_edge_uses_cloud_audio_and_falls_back_for_empty_or_failed_reply(self):
        async def write_audio(path):
            Path(path).write_bytes(b"fixture")

        async def write_nothing(path):
            Path(path).write_bytes(b"")

        with (
            patch.object(tts_engine.config, "ALLOW_CLOUD_TTS", True),
            patch.object(tts_engine, "synthesize_local", return_value=self.wav) as local,
        ):
            client = self.edge.Communicate.return_value
            for response, expected in ((write_audio, self.mp3), (write_nothing, self.wav),
                                       (OSError("offline"), self.wav)):
                client.save = AsyncMock(side_effect=response)
                self.assertEqual(await self.engine._synthesize("sample", self.mp3), expected)
            self.assertEqual(local.await_count, 2)
            self.assertEqual(self.edge.Communicate.call_count, 3)

    async def test_cloud_cancellation_does_not_start_local_fallback(self):
        self.edge.Communicate.return_value.save = AsyncMock(side_effect=asyncio.CancelledError())
        with (
            patch.object(tts_engine.config, "ALLOW_CLOUD_TTS", True),
            patch.object(tts_engine, "synthesize_local") as local,
        ):
            with self.assertRaises(asyncio.CancelledError):
                await self.engine._synthesize("interrupted", self.mp3)
        local.assert_not_called()

    async def test_utterance_stays_out_of_windows_and_ffmpeg_command_arguments(self):
        utterance = "literal : $value ; & ' <speak> ü"
        for platform in ("win32", "linux"):
            with self.subTest(platform=platform):
                proc = MagicMock(returncode=0)
                proc.wait = AsyncMock(return_value=0)
                Path(self.wav).write_bytes(b"0" * 64)
                with (
                    patch.object(sys, "platform", platform),
                    patch.dict(os.environ, {"SystemRoot": "C:/Windows"}),
                    patch.object(local_speech.subprocess, "CREATE_NO_WINDOW", 0, create=True),
                    patch.object(local_speech.shutil, "which", return_value="/usr/bin/ffmpeg"),
                    patch.object(asyncio, "create_subprocess_exec", return_value=proc) as spawn,
                ):
                    self.assertEqual(await local_speech.synthesize_local(utterance, self.folder), self.wav)
                argv = spawn.call_args.args
                self.assertNotIn(utterance, " ".join(argv))
                self.assertEqual(spawn.call_args.kwargs["cwd"], self.folder)
                self.assertEqual((self.folder / "speech.txt").read_text(encoding="utf-8"), utterance)
                self.assertIn("speech.txt", " ".join(argv))

    async def test_cancel_reaps_local_child_before_returning(self):
        launched = asyncio.Event()
        children = []
        spawn = asyncio.create_subprocess_exec

        async def start_fixture(*_, **kwargs):
            child = await spawn(sys.executable, "-c", "import time; time.sleep(10)", **kwargs)
            children.append(child)
            launched.set()
            return child

        with (
            patch.object(local_speech.shutil, "which", return_value="/fixture/ffmpeg"),
            patch.object(asyncio, "create_subprocess_exec", start_fixture),
        ):
            task = asyncio.create_task(local_speech.synthesize_local("sample", self.folder))
            try:
                await asyncio.wait_for(launched.wait(), timeout=3)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, timeout=3)
        self.assertIsNotNone(children[0].returncode)
