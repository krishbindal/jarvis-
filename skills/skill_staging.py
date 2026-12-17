"""Review model requests and stage inert proposals outside the skills package."""
from __future__ import annotations

import ast
import json
from pathlib import Path, PureWindowsPath
import re

import config
from core.action_policy import ApprovalPreview, check_action

_NAME = re.compile(r"[a-z][a-z0-9_]{1,48}\Z")
DEFAULT_STAGING_DIR = Path(__file__).resolve().parents[1] / "data" / "generated_skills_pending"


def _failure(message, status="error"):
    return {"success": False, "status": status, "message": message}


def review_prompt(skill, provider, prompt):
    if not config.ENABLE_SKILL_GENERATION:
        return _failure("Enable JARVIS_ENABLE_SKILL_GENERATION to request a draft.", "disabled")
    if type(prompt) is not str or not prompt.strip() or len(prompt) > 8192:
        return _failure("Supply a short skill request.", "invalid_request")
    return check_action(f"skill:{skill}", ApprovalPreview(
        f"Send skill instructions to {provider} for a draft",
        json.dumps(prompt, ensure_ascii=True),
    ))


def extract_skill_name(code: str) -> str | None:
    """Read a literal declared skill name without evaluating untrusted Python."""
    if type(code) is not str or not 0 < len(code) <= 20_000:
        return None
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return None
    names = [
        node.value.value for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "SKILL_NAME" for target in node.targets)
        and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
    ]
    return names[0] if len(names) == 1 else None


def stage_response(raw):
    if type(raw) is not str:
        return _failure("No skill draft returned.")
    code = raw.strip().removeprefix("```python").removeprefix("```").removesuffix("```").strip()
    name = extract_skill_name(code)
    if name is None:
        return _failure("Expected valid Python with one static SKILL_NAME, up to 20,000 characters.")
    return stage_skill_candidate(code, name)


def stage_skill_candidate(code: str, proposed_name: str, output_dir: Path | None = None) -> dict:
    """Review the exact candidate before creating an exclusive, non-module file."""
    if not config.ENABLE_SKILL_GENERATION:
        return _failure("Skill generation is disabled.", "disabled")
    if (type(proposed_name) is not str or not _NAME.fullmatch(proposed_name)
            or PureWindowsPath(proposed_name).is_reserved()):
        return _failure("Invalid or reserved skill name.")
    if extract_skill_name(code) != proposed_name:
        return _failure("Expected valid Python with one matching SKILL_NAME.")
    folder = DEFAULT_STAGING_DIR
    if output_dir is not None and Path(output_dir) != folder:
        return _failure("Only the pending review directory is permitted.")
    candidate = folder / f"{proposed_name}.py.pending"
    details = json.dumps({"destination": str(candidate), "source": code}, ensure_ascii=True, indent=2)
    denied = check_action("stage_skill", ApprovalPreview(
        f"Save {candidate.name} for manual review only", details))
    if denied is not None:
        return denied
    try:
        # Recheck after the dialog and before creation, including parent junctions.
        if not config.ENABLE_SKILL_GENERATION or folder.resolve() != folder:
            return _failure("Staging directory unavailable.")
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if folder.resolve(strict=True) != folder:
            return _failure("Staging directory changed.")
        with candidate.open("xb") as stream:
            stream.write(code.encode("utf-8"))
    except FileExistsError:
        return _failure("A candidate with that name already exists.")
    except (OSError, RuntimeError, UnicodeError):
        return _failure("Could not stage the candidate.")
    return {
        "success": True, "status": "pending_review",
        "message": f"Saved {candidate.name} for manual review. No installation or execution occurred.",
        "output": {"filename": candidate.name, "path": str(candidate)},
    }
