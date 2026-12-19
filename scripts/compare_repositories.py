"""Build the pinned file inventory for docs/OPENJARVIS_COMPARISON.md, without executing upstream code."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import subprocess
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
BASE = "7b5f44108219b6d336c21a84858430bc682db455"
REFERENCE = "efc83dbcf435f1161afdc9f55a20260ba725810f"
PROJECTS = {"JARVIS": ("krishbindal/jarvis-", BASE), "OpenJarvis": ("open-jarvis/OpenJarvis", REFERENCE)}


def files(snapshot):
    if snapshot.get("truncated") is not False or snapshot.get("sha") != REFERENCE:
        raise ValueError("Supply the complete GitHub tree for the pinned upstream revision.")
    local = subprocess.check_output(["git", "ls-tree", "-rzl", BASE], cwd=ROOT)
    for line in local.decode().strip("\0").split("\0"):
        meta, path = line.split("\t", 1)
        mode, kind, sha, size = meta.split()
        if kind == "blob":
            yield "JARVIS", path, int(size), sha
    for item in snapshot["tree"]:
        if item["type"] == "blob":
            yield "OpenJarvis", item["path"], item["size"], item["sha"]


def source(project, path):
    repo, commit = PROJECTS[project]
    return f"https://github.com/{repo}/blob/{commit}/{quote(path)}"


def counts(paths):
    return {
        "files": len(paths),
        "Python": sum(p.endswith(".py") for p in paths),
        "test modules": sum(p.startswith("tests/") and Path(p).match("test_*.py") for p in paths),
        "workflows": sum(p.startswith(".github/workflows/") and p.endswith((".yml", ".yaml")) for p in paths),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tree", type=Path, help="Recursive GitHub Git Trees JSON for OpenJarvis")
    parser.add_argument("destination", type=Path, help="New inventory CSV")
    args = parser.parse_args()
    rows = list(files(json.loads(args.tree.read_text(encoding="utf-8-sig"))))
    for project in PROJECTS:
        print(project, counts([path for name, path, *_ in rows if name == project]))
    with args.destination.open("x", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["Project", "Path", "Bytes", "Git blob", "Source URL"])
        for project, path, size, sha in rows:
            writer.writerow([project, path, size, sha, source(project, path)])


if __name__ == "__main__":
    main()
