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


def run_tests(pattern):
    def on_exit():
        threads = [{"name": thread.name, "daemon": thread.daemon} for thread in threading.enumerate()]
        print("Python atexit reached. Threads:", json.dumps(threads), file=sys.stderr, flush=True)

    atexit.register(on_exit)
    suite = unittest.defaultTestLoader.discover("tests", pattern=pattern)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return int(not result.testsRun or not result.wasSuccessful())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pattern", default="test*.py", help="unittest discovery filename pattern")
    parser.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child:
        return run_tests(args.pattern)

    root = Path(__file__).resolve().parents[1]
    args.artifacts.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="coverage-run-", dir=args.artifacts)).resolve()
    command = [
        sys.executable, "-u", "-X", "faulthandler", "-m", "coverage", "run", "--branch",
        "--source=core,brain,executor,voice,automation,skills,ui,triggers,memory,utils",
        "-m", "scripts.coverage_tests", "--child", "--pattern", args.pattern,
    ]
    summary = {
        **checkout_state(root), "python": platform.python_version(), "platform": platform.platform(),
        "pattern": args.pattern, "command": command, "returncode": None,
    }
    record = run_dir / "process.json"
    record.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"Recording coverage test process in {run_dir}", flush=True)
    # Write directly to disk so partial logs survive even if the parent is killed.
    log = run_dir / "tests.log"
    with log.open("wb") as output:
        proc = subprocess.run(command, cwd=root, stdout=output, stderr=subprocess.STDOUT,
                              env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    summary["returncode"] = proc.returncode
    record.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    # Keep CI output readable on hosts whose native console encoding differs.
    with log.open(encoding="utf-8", errors="replace") as captured:
        for line in captured:
            sys.stdout.buffer.write(line.encode(sys.stdout.encoding or "utf-8", errors="backslashreplace"))
    print(f"\ncoverage run exited {proc.returncode}", flush=True)
    # POSIX signal termination and wide Windows exit codes stay exact in JSON.
    return int(proc.returncode != 0)


if __name__ == "__main__":
    raise SystemExit(main())
