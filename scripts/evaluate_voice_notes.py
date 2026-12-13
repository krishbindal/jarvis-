"""Replay a spoken 'search my notes for maple' against an isolated local folder."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wav", type=Path)
    wav = parser.parse_args().wav.resolve()
    os.environ["JARVIS_ALLOW_CLOUD_STT"] = "0"
    os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
    import config
    from core.app import JarvisApp
    from core.context_state import ContextState
    from memory.notes import notes_query
    from scripts.evaluate_voice_wav import deliver_wav, VoiceListener
    from utils.events import EventBus

    if config.ALLOW_CLOUD_STT:
        parser.error("Disable cloud recognition.")
    app = JarvisApp.__new__(JarvisApp)
    app._events = EventBus()
    app._context = ContextState()
    app._interactions = Mock()
    commands, results = [], []
    app._events.subscribe("command_received", commands.append)
    app._events.subscribe("command_result", results.append)
    listener = VoiceListener(app._events)
    if listener.rec is None:
        parser.error("Set VOICE_MODEL_PATH to a Vosk model directory.")
    deliver_wav(app._events, listener, wav)
    command = commands[0] if len(commands) == 1 else {}
    text = command.get("text", "")
    with TemporaryDirectory() as folder, patch.object(config, "KNOWLEDGE_DIR", folder), \
            patch.object(config, "ENABLE_KNOWLEDGE_INDEXER", True):
        path = Path(folder) / "trees.md"
        path.write_text("maple sample 17", encoding="utf-8")
        # Only the read-only note search may enter the worker.
        if notes_query(text) and command.get("source") == "voice":
            app._process_command_threaded(command)
            path.unlink()
            app._process_command_threaded(command)
    passed = (len(results) == 2 and results[0]["status"] == "notes_found"
              and "maple sample 17" in results[0]["message"] and "trees.md" in results[0]["message"]
              and results[1]["status"] == "notes_no_match"
              and "sample 17" not in str(app._interactions.mock_calls))
    print(json.dumps({"primary": text, "exact_transcript": text == "search my notes for maple",
                      "results": results, "passed": passed}, indent=2))
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
