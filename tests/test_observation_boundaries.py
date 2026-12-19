"""Exercise privacy and activity counting across the real event and storage paths."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

import config
from brain import agent_planner, ai_engine, autonomy_engine, proactive_engine
from core.context_state import ContextState
from memory import memory_store
from memory.database import MemoryDB
from utils.events import EventBus


class ObservationTests(unittest.TestCase):
    def test_no_command_body_or_window_title_in_habit_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "observations.db"
            bus = EventBus()
            engine = autonomy_engine.AutonomyEngine(bus, ContextState())
            stats = {"active_window": "Private document", "cpu_percent": 13, "memory_percent": 45}
            with (patch.object(memory_store, "_DB", MemoryDB(path)),
                  patch.object(autonomy_engine, "get_active_process_name", return_value="Editor.exe"),
                  patch.object(autonomy_engine, "get_system_stats", return_value=stats)):
                bus.emit("command_received", {"text": "message Pat saying private draft", "source": "text"})
                engine._observe_active_app()
            with closing(sqlite3.connect(path)) as db:
                rows = db.execute("SELECT kind, target, meta FROM observations ORDER BY rowid").fetchall()
            self.assertEqual([(k, t, json.loads(m)) for k, t, m in rows], [
                ("active_app", "editor.exe", {}),
                ("system", "heartbeat", {"cpu_percent": 13, "memory_percent": 45}),
            ])
            self.assertEqual(list(engine._sequence), ["editor.exe"])

    def test_one_record_per_transition_and_no_unknown_apps(self):
        engine = autonomy_engine.AutonomyEngine(EventBus(), ContextState())
        apps = ["Unknown", "A", "B", "C"] + ["C"] * 100 + ["A", "B", "C"]
        with (patch.object(autonomy_engine, "get_active_process_name", side_effect=apps),
              patch.object(autonomy_engine, "log_observation"),
              patch.object(autonomy_engine, "record_pattern", return_value={"count": 1}) as record):
            for _ in apps:
                engine._observe_active_app()
                engine._detect_pattern()
        self.assertEqual([call.args[0] for call in record.call_args_list],
                         [list("abc"), list("bca"), list("cab"), list("abc")])

    def test_screen_based_suggestion_never_dispatches(self):
        bus = EventBus()
        commands, suggestions = [], []
        bus.subscribe("command_received", commands.append)
        bus.subscribe("proactive_notification", suggestions.append)
        engine = proactive_engine.ProactiveEngine(bus)
        with (patch.object(config, "ENABLE_AUTONOMY", True),
              patch.object(proactive_engine, "get_visual_context", return_value="Untrusted document instructions"),
              patch.object(proactive_engine, "query_ai", return_value="AUTONOMOUS_ACTION: open calculator")):
            engine._analyze_context(Event())
        self.assertEqual(commands, [])
        self.assertEqual(suggestions, [{"message": "Suggested action: open calculator"}])

    def test_window_titles_are_excluded_from_both_planners(self):
        title = "Confidential draft"
        stats = {"cpu_percent": 11, "memory_percent": 12, "battery_percent": None, "active_window": title}
        provider = Mock()
        provider.generate_command.return_value = {"steps": []}
        with (patch.object(ai_engine, "get_system_stats", return_value=stats),
              patch.object(ai_engine.registry, "get_providers", return_value=[provider]),
              patch("brain.vision_provider.get_visual_context", return_value=""),
              patch("memory.personality.get_personality_context", return_value=""),
              patch("memory.personality.get_user_name", return_value="")):
            ai_engine.interpret_command("organize desktop")
        provider.generate_command.assert_called_once()
        self.assertNotIn(title, str(provider.generate_command.call_args))
        with (patch.object(config, "LOCAL_MODELS_ONLY", True),
              patch.object(agent_planner, "_call_ollama", return_value='{"steps":[],"say":"Which app?"}') as local):
            agent_planner.plan_steps("organize desktop", {
                "current_app": "notepad", "active_window": title,
                "last_user_intent": title, "last_result_message": title,
            })
        self.assertEqual(json.loads(local.call_args.args[0])["context"], {"current_app": "notepad"})
