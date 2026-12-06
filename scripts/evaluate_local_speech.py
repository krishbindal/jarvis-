"""Evaluate local synthesis by transcribing its WAV output with offline Vosk."""
import argparse
import asyncio
import json
from pathlib import Path
import sys
import tempfile
from time import perf_counter
import wave


async def evaluate(model_path):
    from vosk import KaldiRecognizer, Model
    from voice.local_speech import synthesize_local

    model = Model(str(model_path))
    trials = []
    for phrase in ("open the calculator", "what was your last reply", "what happened to my last command"):
        with tempfile.TemporaryDirectory() as folder:
            start = perf_counter()
            path = await synthesize_local(phrase, Path(folder))
            render_ms = (perf_counter() - start) * 1000
            with wave.open(path, "rb") as audio:
                if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
                    raise ValueError("This evaluation requires 16-bit mono PCM output.")
                recognizer = KaldiRecognizer(model, audio.getframerate())
                segments = []
                while frame := audio.readframes(4000):
                    if recognizer.AcceptWaveform(frame):
                        segments.append(json.loads(recognizer.Result())["text"])
                segments.append(json.loads(recognizer.FinalResult())["text"])
                transcript = " ".join(segment for segment in segments if segment)
                trials.append({"phrase": phrase, "transcript": transcript, "passed": transcript == phrase,
                               "frames": audio.getnframes(), "rate_hz": audio.getframerate(),
                               "synthesis_ms": round(render_ms, 2)})
    passed = sum(trial["passed"] for trial in trials)
    print(json.dumps({"platform": sys.platform, "model": model_path.name,
                      "passed": passed, "total": len(trials), "trials": trials}, indent=2))
    return int(passed != len(trials))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path, help="Extracted Vosk model directory")
    return asyncio.run(evaluate(parser.parse_args().model))


if __name__ == "__main__":
    raise SystemExit(main())
