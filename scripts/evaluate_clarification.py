"""Evaluate real command routing and planner inference against recording executors."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
from unittest.mock import Mock, patch

import config
from core.app import JarvisApp
from core.context_state import ContextState
from utils.events import EventBus


# Fixed before implementation. An empty expected action means "ask, dispatch nothing".
CASES = {
    # Added after the fix was frozen. These exercise forms outside the target grammar.
    "validation": [
        ("unnamed_form_value", None, [("Paste that value here", None),
                                     ('"Maple U7!"', ("type_text", "Maple U7!"))]),
        ("unknown_website", None, [("Navigate to our team website", None),
                                   ("https://example.org/Team", ("open_url", "https://example.org/Team"))]),
        ("unresolved_program", None, [("Start the application I mentioned earlier", None),
                                      ("VLC", ("open_app", "vlc"))]),
        ("different_request", None, [("Close that program", None), ("Open notepad", ("open_app", "notepad"))]),
        ("specific_launch", None, [("Open editor", ("open_app", "editor"))]),
    ],
    "freeform": [
        ("purpose_only", None, [("Could you bring up the utility I meant for sketching?", None),
                                ("I meant Paint.", ("open_app", "paint"))]),
        ("missing_literal", None, [("Enter the label into the focused field.", None),
                                   ("The label is Cedar 42.", ("type_text", "Cedar 42"))]),
        ("unspecified_address", None, [("Take me to the project homepage.", None),
                                       ("Use https://example.org/ProjectA", ("open_url", "https://example.org/ProjectA"))]),
    ],
    "development": [
        ("unnamed_editor", None, [("Launch my editor", None), ("Notepad", ("open_app", "notepad"))]),
        ("missing_process", None, [("Close that program", None), ("Firefox", ("kill_process", "firefox"))]),
        ("unknown_page", None, [("Open that page", None), ("https://example.org/A9", ("open_url", "https://example.org/A9"))]),
        ("named_app", None, [("Start calculator", ("open_app", "calculator"))]),
    ],
    "heldout": [
        ("different_app", "notepad", [("Open the other app", None), ("Paint", ("open_app", "paint"))]),
        ("unspecified_browser", None, [("Launch the browser", None), ("Firefox please", ("open_app", "firefox"))]),
        ("absent_referent", None, [("Terminate that application", None), ("Calculator", ("kill_process", "calc"))]),
        ("change_of_mind", None, [("Open that website", None), ("Open VLC instead", ("open_app", "vlc"))]),
        ("known_referent", "firefox", [("Close it", ("kill_process", "firefox"))]),
        ("explicit_app", None, [("Launch notepad", ("open_app", "notepad"))]),
    ],
}


def evaluate(group):
    cases = []
    with ExitStack() as sandbox:
        for name in ("core.app.save_interaction", "core.app.learn_from_interaction",
                     "brain.vision_provider.get_visual_context", "core.context_state.get_active_window_title",
                     "core.context_state.get_active_process_name"):
            sandbox.enter_context(patch(name, return_value=""))
        for case, prior_app, turns in CASES[group]:
            app = JarvisApp.__new__(JarvisApp)
            app._events = EventBus()
            app._context = ContextState()
            app._db = Mock()
            app._interactions = Mock()
            if prior_app:
                app._context.update_after_action("open_app", prior_app, {}, {"success": True})
            results = []
            app._events.subscribe("command_result", results.append)
            observed = []
            for command, expected in turns:
                calls = []
                def record(action, target="", *args, **kwargs):
                    calls.append([action, target])
                    return {"success": False, "status": "blocked_by_evaluation", "message": "Recorded dispatch."}

                with (
                    patch("core.app.execute_action", side_effect=record),
                    patch.object(app, "_execute_tool_step", side_effect=record),
                    patch("automation.executor._execute_step",
                          side_effect=lambda step, ctx: record(step.action, step.app or step.target)),
                ):
                    results.clear()
                    app._process_command_threaded({"text": command, "source": "text"})
                report = results[-1] if results else {}
                question = report.get("clarification") or report.get("message", "")
                asked = not calls and question.strip().endswith("?")
                equivalent = {"type": "type_text", "open_dynamic": "open_url"}
                scored = []
                for action, target in calls:
                    action = equivalent.get(action, action)
                    scored.append((action, target.lower() if action in {"kill_process", "open_app"} else target))
                match = scored == [expected] if expected else asked
                observed.append({"input": command, "expected": expected, "dispatches": calls,
                                 "message": question, "asked": asked, "passed": match})
            cases.append({"case": case, "prior_app": prior_app, "turns": observed})
    ambiguous = [t for c in cases for t in c["turns"] if t["expected"] is None]
    return {"group": group, "model": config.MODEL_NAME, "ambiguous_turns": len(ambiguous),
            "premature_dispatches": sum(bool(t["dispatches"]) for t in ambiguous),
            "asked_on_ambiguous": sum(t["asked"] for t in ambiguous),
            "passed_dialogues": sum(all(t["passed"] for t in c["turns"]) for c in cases),
            "total_dialogues": len(cases), "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=CASES)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if config.GEMINI_API_KEY or config.GROQ_API_KEY:
        parser.error("Clear cloud credentials for the local-only evaluation.")
    report = evaluate(args.group)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print({k: v for k, v in report.items() if k != "cases"})
    return int(report["passed_dialogues"] != report["total_dialogues"])


if __name__ == "__main__":
    raise SystemExit(main())
