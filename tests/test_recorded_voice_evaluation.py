"""Safety checks for real-recording benchmark selection and input format."""
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

from scripts.evaluate_spoken_stop import evaluate, replay, sample_paths
from scripts.evaluate_stop_holdout import speaker


class RecordedSpeechTests(unittest.TestCase):
    def test_same_speaker_excluded_even_under_unknown_label(self):
        token = speaker("mini_speech_commands/stop/a4ce332d_nohash_3.wav")
        self.assertEqual(token, speaker("./_unknown_/five_a4ce332d_nohash_7.wav.wav"))
        self.assertEqual(token, speaker("./down/a4ce332d_nohash_1.wav"))
        self.assertNotEqual(token, speaker("./stop/bb123456_nohash_3.wav"))
        with self.assertRaises(ValueError):
            speaker("unknown.wav")

    def test_selection_is_stable_and_does_not_mix_labels(self):
        archive = Mock()
        paths = [f"mini_speech_commands/stop/{i}.wav" for i in range(1000)]
        archive.namelist.return_value = paths + ["mini_speech_commands/go/1.wav"]
        chosen = sample_paths(archive, "stop", 10)
        archive.namelist.return_value = paths[::-1]
        self.assertEqual(chosen, sample_paths(archive, "stop", 10))
        self.assertEqual(len(set(chosen)), 10)
        with self.assertRaises(ValueError):
            sample_paths(archive, "up", 10)

    def test_wrong_digest_cannot_start_evaluation_or_overwrite_output(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ):
            archive = Path(folder) / "audio.zip"
            archive.write_bytes(b"not the corpus")
            with self.assertRaises(ValueError):
                evaluate(archive, 1, archive)
            self.assertEqual(archive.read_bytes(), b"not the corpus")

    def test_unsupported_audio_does_not_wake_listener(self):
        raw = io.BytesIO()
        with wave.open(raw, "wb") as writer:
            writer.setparams((1, 2, 8000, 0, "NONE", ""))
            writer.writeframes(bytes(16000))
        bus = Mock()
        with self.assertRaises(ValueError):
            replay(bus, Mock(), raw.getvalue())
        bus.emit.assert_not_called()
