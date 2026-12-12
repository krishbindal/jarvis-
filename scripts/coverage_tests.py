"""Record unittest completion, interpreter shutdown and the coverage child's real exit."""
import argparse
import atexit
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import threading
import unittest

from scripts.ci_headless_benchmark import checkout_state


GROUPS = ("qt", "voice", "services", "core")


def module_group(filename):
    if filename.startswith(("test_approval_dialog", "test_conversation_recall", "test_eventbus_qt", "test_qt_")):
        return "qt"
    if filename.startswith(("test_audio_", "test_local_speech", "test_speech_", "test_voice_")):
        return "voice"
    if filename.startswith(("test_autonomy", "test_clipboard_", "test_mcp_", "test_proactive_",
                            "test_reminder_", "test_vision_", "test_web_server")):
        return "services"
    return "core"


class GroupLoader(unittest.TestLoader):
    """Filter before importing test modules so unrelated fixtures stay out of the process."""

    def __init__(self, group):
        super().__init__()
        self.group = group

    def _match_path(self, path, full_path, pattern):
        return super()._match_path(path, full_path, pattern) and (
            self.group == "all" or module_group(path) == self.group
        )


def write_record(path, data):
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(data, indent=2), encoding="utf-8")
    pending.replace(path)


def run_tests(pattern, group, folder):
    def on_exit():
        threads = [{"name": thread.name, "daemon": thread.daemon} for thread in threading.enumerate()]
        print("Python atexit reached. Threads:", json.dumps(threads), file=sys.stderr, flush=True)
        write_record(folder / "shutdown.json", {"threads": threads})

    atexit.register(on_exit)
    suite = GroupLoader(group).discover("tests", pattern=pattern)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    passed = result.testsRun > 0 and result.wasSuccessful()
    write_record(folder / "unittest.json", {
        "successful": passed, "tests": result.testsRun, "failures": len(result.failures),
        "errors": len(result.errors), "skipped": len(result.skipped),
        "unexpected_successes": len(result.unexpectedSuccesses),
    })
    return int(not passed)


def run_coverage(root, artifacts, pattern, group):
    run_dir = Path(tempfile.mkdtemp(prefix=f"coverage-run-{group}-", dir=artifacts)).resolve()
    command = [
        sys.executable, "-u", "-X", "faulthandler", "-m", "coverage", "run", "--branch",
        "--source=core,brain,executor,voice,automation,skills,ui,triggers,memory,utils",
        "-m", "scripts.coverage_tests", "--child", "--pattern", pattern,
        "--group", group, "--artifacts", str(run_dir),
    ]
    summary = {
        **checkout_state(root), "python": platform.python_version(), "platform": platform.platform(),
        "pattern": pattern, "group": group, "command": command, "returncode": None,
    }
    record = run_dir / "process.json"
    write_record(record, summary)
    print(f"Recording coverage test process in {run_dir}", flush=True)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    if group != "all" or pattern != "test*.py":
        # A diagnostic subset must never replace the complete coverage measurement.
        env["COVERAGE_FILE"] = str(run_dir / "coverage.data")
    log = run_dir / "tests.log"
    with log.open("wb") as output:
        proc = subprocess.run(command, cwd=root, stdout=output, stderr=subprocess.STDOUT, env=env)
    summary["returncode"] = proc.returncode
    summary["atexit_reached"] = (run_dir / "shutdown.json").is_file()
    result = run_dir / "unittest.json"
    try:
        outcome = json.loads(result.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        outcome = None
    summary["unittest"] = outcome
    write_record(record, summary)
    with log.open(encoding="utf-8", errors="replace") as captured:
        for line in captured:
            sys.stdout.buffer.write(line.encode(sys.stdout.encoding or "utf-8", errors="backslashreplace"))
    print(f"\ncoverage run exited {proc.returncode}", flush=True)
    if not isinstance(outcome, dict) or outcome.get("successful") is not True:
        print("Missing or unsuccessful unittest completion record.", file=sys.stderr)
        return 1
    # POSIX signal termination and wide Windows exit codes stay exact in JSON.
    return int(proc.returncode != 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pattern", default="test*.py", help="unittest discovery filename pattern")
    parser.add_argument("--group", choices=("all", "split", *GROUPS), default="all",
                        help="Run one group or split the suite into independent coverage processes.")
    parser.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        return run_tests(args.pattern, args.group, args.artifacts)

    root = Path(__file__).resolve().parents[1]
    args.artifacts.mkdir(parents=True, exist_ok=True)
    if args.group != "split":
        status = run_coverage(root, args.artifacts, args.pattern, args.group)
        if status and sys.platform == "win32" and args.group == "all" and args.pattern == "test*.py":
            print("Full Windows run failed. Collecting isolated diagnostics.", flush=True)
            for group in GROUPS:
                run_coverage(root, args.artifacts, args.pattern, group)
        return status

    # Continue gathering evidence from all groups even when one process fails.
    results = [run_coverage(root, args.artifacts, args.pattern, group) for group in GROUPS]
    return max(results)


if __name__ == "__main__":
    raise SystemExit(main())
