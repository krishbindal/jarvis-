"""Load only declared, bundled JARVIS skills. Loose Python files are inert."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import re
import sys
from typing import Any

from core.skill_policy import BUNDLED, denial
from utils.logger import get_logger

logger = get_logger(__name__)
SKILLS_DIR = Path(__file__).resolve().parent
_loaded_skills: dict[str, dict[str, Any]] = {}
_handlers = {}


def discover_skills():
    """Check the module origin before import. Never enumerate or import drop-ins."""
    global _loaded_skills
    loaded = {}
    for name, manifest in BUNDLED.items():
        module_name = f"skills.{manifest.module}"
        file = SKILLS_DIR / (manifest.module + ".py")
        try:
            spec = importlib.util.find_spec(module_name)
            if (not file.is_file() or file.is_symlink() or file.resolve() != file
                    or spec is None or not spec.origin or Path(spec.origin).absolute() != file):
                logger.warning("[SKILLS] Unexpected module location for %s", name)
                continue
            mod = importlib.import_module(module_name)
            handler = mod.execute
            if (mod.SKILL_NAME != name or handler.__module__ != module_name
                    or not callable(handler) or not mod.SKILL_PATTERNS
                    or _handlers.setdefault(name, handler) is not handler):
                logger.warning("[SKILLS] Invalid or replaced entry point for %s", name)
                continue
            loaded[name] = {
                "name": name,
                "patterns": tuple(re.compile(p, re.IGNORECASE) for p in mod.SKILL_PATTERNS),
                "description": mod.SKILL_DESCRIPTION,
                "execute": handler,
                "source": str(file),
            }
        except Exception as exc:
            logger.error("[SKILLS] Could not load %s (%s)", name, type(exc).__name__)
    _loaded_skills = loaded
    return {key: dict(value) for key, value in loaded.items()}


def available_names():
    return frozenset(k for k, v in _loaded_skills.items() if k in BUNDLED and v.get("execute") is _handlers.get(k))


def match_skill(text):
    # Preserve routing for disabled skills so an alternate planner cannot take over.
    for name, skill in _loaded_skills.items():
        for pattern in skill["patterns"]:
            match = pattern.search(text)
            if match:
                return {"skill_name": name, "match": match, "description": skill["description"]}
    return None


def execute_skill(skill_name, target, extra=None):
    blocked = denial(skill_name)
    if blocked:
        return blocked
    handler = _handlers.get(skill_name)
    module = sys.modules.get("skills." + BUNDLED[skill_name].module)
    if (handler is None or _loaded_skills.get(skill_name, {}).get("execute") is not handler
            or getattr(module, "execute", None) is not handler):
        return {"success": False, "status": "skill_unavailable",
                "message": "The bundled skill is missing or changed. Review the installation."}
    try:
        result = handler(target, {} if extra is None else extra)
        if not isinstance(result, dict) or type(result.get("success")) is not bool:
            return {"success": False, "status": "unverified", "message": "The skill returned no valid result."}
        return result
    except Exception as exc:
        logger.error("[SKILLS] Execution failed for %s (%s)", skill_name, type(exc).__name__)
        return {"success": False, "status": "error", "message": "Skill execution failed."}


def list_skills():
    return [{"name": s["name"], "description": s["description"], "source": s["source"]}
            for s in _loaded_skills.values()]


discover_skills()
