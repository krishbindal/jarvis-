# Copyright 2025 The OpenJarvis Authors. Apache-2.0, see third_party/openjarvis/LICENSE.
# Adapted skills/security.py capability validation and bundled/unreviewed trust tiers.
"""Policy for the built-in skill entry points. This is not a Python sandbox."""
from dataclasses import dataclass
from functools import wraps
import json
import os
from threading import Lock
from types import MappingProxyType

# Load source-install settings before reading the two restrictive overrides.
import config
from core.action_policy import ApprovalPreview, check_action
from core.command_control import cancelled_result, command_cancelled


@dataclass(frozen=True)
class Manifest:
    module: str
    required_capabilities: tuple[str, ...]


# Each declaration covers the whole skill, including alternate modes.
BUNDLED = MappingProxyType({
    "automation": Manifest("automation_agent", ("network:request", "workflow:submit")),
    "browser": Manifest("browser_agent", ("network:request", "browser:launch")),
    "code_buddy": Manifest("code_buddy", ("network:request", "screen:share", "model:query")),
    "communication": Manifest("communication_skill", ("network:request", "browser:launch", "message:send")),
    "forge": Manifest("forge_skill", ("network:request", "model:query", "filesystem:write")),
    "genesis": Manifest("genesis_agent", ("network:request", "model:query", "filesystem:write")),
    "instagram": Manifest("instagram_skill", ("network:request", "browser:launch", "app:launch")),
    "music": Manifest("music_player", ("network:request", "filesystem:write", "audio:play", "process:launch")),
    "reminder": Manifest("reminder", ("notification:show", "audio:play", "timer:schedule")),
    "deep_research": Manifest("research_skill", ("network:request",)),
    "system_agent": Manifest("system_agent", ("network:request", "model:query", "shell:execute",
                                               "filesystem:write", "process:launch")),
    "system_mechanic": Manifest("system_mechanic", ("system:read", "filesystem:write", "filesystem:delete")),
})
CAPABILITIES = frozenset(cap for m in BUNDLED.values() for cap in m.required_capabilities)
DANGEROUS_CAPABILITIES = frozenset({"shell:execute", "filesystem:write", "filesystem:delete",
                                    "screen:share", "message:send", "workflow:submit"})


def validate_capabilities(manifest, allowed):
    return [cap for cap in manifest.required_capabilities if cap not in allowed]


def _blocked(key):
    raw = os.getenv(key, "")
    return frozenset(v.strip().casefold() for v in raw.split(",")) if raw.strip() else frozenset()


_DISABLED = _blocked("JARVIS_BLOCK_SKILLS")
_DENIED = _blocked("JARVIS_BLOCK_SKILL_CAPABILITIES")
_session = set()
_lock = Lock()


def _effective(name):
    manifest = BUNDLED[name]
    if name == "reminder" and config.ALLOW_CLOUD_TTS:
        return Manifest(manifest.module, (*manifest.required_capabilities, "network:request"))
    return manifest


def _reason(name, *, session=True):
    if name not in BUNDLED:
        return "Unreviewed skill."
    if _DISABLED.difference(BUNDLED) or _DENIED.difference(CAPABILITIES):
        return "Check JARVIS_BLOCK_SKILLS and JARVIS_BLOCK_SKILL_CAPABILITIES for unknown entries."
    if name in _DISABLED:
        return "Blocked by startup settings."
    missing = validate_capabilities(_effective(name), CAPABILITIES - _DENIED)
    if missing:
        return "Blocked capabilities — " + ", ".join(missing)
    if session:
        with _lock:
            if name in _session:
                return "Blocked in this session."
    return ""


def denial(name):
    reason = _reason(name)
    if reason:
        return {"success": False, "status": "skill_blocked", "message": f"Skill {name} unavailable. {reason}"}
    return None


def skill_entry(name):
    """Guard direct imports and routed calls. Existing effect-specific checks still apply."""
    def decorate(fn):
        @wraps(fn)
        def guarded(*args, **kwargs):
            if command_cancelled():
                return cancelled_result()
            blocked = denial(name)
            if blocked:
                return blocked
            return fn(*args, **kwargs)
        return guarded
    return decorate


def settings(operation, name=""):
    from skills import available_names
    available = available_names()
    if operation == "list":
        lines = ["Bundled skill permissions • existing approvals and provider settings still apply"]
        for key in BUNDLED:
            state = (_reason(key) or "Allowed") if key in available else "Unavailable"
            caps = ", ".join(_effective(key).required_capabilities)
            lines.append(f"{key} — {state} — {caps}")
        lines.append("Use Disable skill NAME or Enable skill NAME for this session.")
        return {"success": True, "status": "skill_inventory", "message": "\n".join(lines)}
    if name not in available or name not in BUNDLED or operation not in {"enable", "disable"}:
        return {"success": False, "status": "unknown_skill", "message": "Choose a name from Skill permissions."}
    if _reason(name, session=False):
        return denial(name)
    with _lock:
        if (name in _session) == (operation == "disable"):
            return {"success": True, "status": "skill_unchanged", "message": f"No change needed for {name}."}
    caps = _effective(name).required_capabilities
    preview = ApprovalPreview(f"{operation.title()} skill {name} until JARVIS exits?", json.dumps({
        "skill": name, "capabilities": caps, "sensitive": sorted(DANGEROUS_CAPABILITIES.intersection(caps)),
        "scope": "Future calls to this skill only. Existing task approvals remain required."
    }, indent=2))
    refused = check_action("manage_skill", preview)
    if refused is not None:
        return refused
    with _lock:
        if command_cancelled():
            return cancelled_result()
        if operation == "disable":
            _session.add(name)
        else:
            _session.discard(name)
    return {"success": True, "status": "skill_updated", "message": f"{operation.title()}d {name} until exit."}
