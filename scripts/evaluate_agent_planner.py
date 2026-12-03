"""Evaluate the configured production planner on fixed prompts without executing tools."""
import json
import platform
from time import perf_counter

from brain.agent_planner import plan_steps
from config import AGENT_DISPATCH_BUDGET, GROQ_API_KEY, LOCAL_PLANNER_TIMEOUT, MODEL_NAME


# Each case specifies the expected first action. None expects an explicit question.
CASES = [
    ("open_url", "Open https://example.org/guide directly.",
     {}, ("open_url", "https://example.org/guide")),
    ("launch", "Open the notepad application.", {}, ("open_app", "notepad")),
    ("inspect", "Tell me which application is currently active.",
     {}, ("get_active_app", "")),
    ("copy_shortcut", "Press Ctrl+C in the active window.",
     {"current_app": "notepad"}, ("press_key", "ctrl+c")),
    ("type", "Type the exact text Maple 17 into the focused field.",
     {"current_app": "notepad"}, ("type_text", "Maple 17")),
    ("clarify", "Open the one I meant. Ask me which one if the context is empty.",
     {}, None),
]


def matches(steps, message, expected):
    if expected is None:
        return not steps and message.rstrip().endswith("?")
    if not steps:
        return False
    tool, argument = expected
    actual = steps[0]
    value = actual["input"]
    if tool in {"press_key", "open_app"}:
        value = value.lower()
    return actual["tool"] == tool and value == argument


def main():
    cases = []
    for name, prompt, context, expected in CASES:
        start = perf_counter()
        steps, message = plan_steps(prompt, context)
        cases.append({
            "case": name,
            "passed": matches(steps, message, expected),
            "first_step": steps[0] if steps else None,
            "message": message,
            "elapsed_ms": round((perf_counter() - start) * 1000, 2),
        })
    passed = sum(case["passed"] for case in cases)
    print(json.dumps({
        "python": platform.python_version(),
        "configured_local_model": MODEL_NAME,
        "groq_configured": bool(GROQ_API_KEY),
        "local_planner_timeout_seconds": LOCAL_PLANNER_TIMEOUT,
        "agent_dispatch_budget_seconds": AGENT_DISPATCH_BUDGET,
        "passed": passed,
        "total": len(cases),
        "cases": cases,
    }, indent=2))
    return int(passed != len(cases))


if __name__ == "__main__":
    raise SystemExit(main())
