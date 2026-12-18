"""Compare complete local automation proposals with fixed synthetic tasks."""
import json
from time import perf_counter

from automation.planner import build_automation_plan
from config import GEMINI_API_KEY, GROQ_API_KEY, LOCAL_PLANNER_TIMEOUT, MODEL_NAME


# A missing expected sequence requires a question with no tool proposals.
CASES = [
    ("single_word", "Place the exact word Maple into the focused field.", [("type", "Maple")]),
    ("mixed_case_text", "Using the keyboard, enter Cedar 17 into the focused field.", [("type", "Cedar 17")]),
    ("two_steps", "Bring the notepad application to the foreground, then look up maple leaves in the browser.",
     [("open_app", "notepad"), ("search", "maple leaves")]),
    ("missing_site", "Find the website I had in mind and go there.", None),
]


def main():
    if GROQ_API_KEY or GEMINI_API_KEY:
        raise SystemExit("Clear cloud credentials for this local-only evaluation.")
    cases = []
    for name, prompt, expected in CASES:
        start = perf_counter()
        plan = build_automation_plan(prompt, {})
        actual = [(s.action, (s.app or s.target) if s.action == "open_app" else s.target) for s in plan.steps]
        if expected is None:
            passed = not actual and plan.status == "clarification_required" and plan.message.endswith("?")
        else:
            passed = actual == expected and not plan.status
        cases.append({"case": name, "prompt": prompt, "expected": expected, "proposed": actual,
                      "status": plan.status, "source": plan.source, "message": plan.message,
                      "elapsed_ms": round((perf_counter() - start) * 1000, 2), "passed": passed})
    total = len(cases)
    passed = sum(c["passed"] for c in cases)
    print(json.dumps({"configured_model": MODEL_NAME, "local_planner_timeout_seconds": LOCAL_PLANNER_TIMEOUT,
                      "passed": passed, "total": total, "cases": cases}, indent=2))
    return int(passed != total)


if __name__ == "__main__":
    raise SystemExit(main())
