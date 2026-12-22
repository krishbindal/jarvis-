from typing import Dict, Any
import time
import re
import config
import requests
from utils.logger import get_logger
from core.command_control import check_provider_stop, command_cancelled, cancelled_result
from core.action_policy import ApprovalPreview, check_action
from core.privacy import redact
from config import LOCAL_PLANNER_TIMEOUT, MODEL_NAME
from brain.providers.base import (
    AIProvider, check_text_completion,
    _safe_json_extract, _validate_steps, _valid_command_response,
)
from brain.provider_config import NORMAL_TIMEOUT, PLANNING_TEMP

OLLAMA_BASE = "http://localhost:11434"
OLLAMA_URL = f"{OLLAMA_BASE}/api/chat"
logger = get_logger(__name__)

# Cached availability check
_available_cache = None
_CACHE_TTL = 30.0
_RETRY_TTL = 3.0


def _canonical(name):
    name = name.strip().casefold()
    return name if ":" in name.split("/")[-1] else name + ":latest"


def _remote(row, canonical):
    return (row.get("remote_host") or row.get("remote_model") or
            any(part.endswith("-cloud") or part == "cloud" for part in canonical.split(":")))


def _has_model(data, model, local_only):
    """Check the requested tag, never silently switch to a different model."""
    if not model.strip() or not isinstance(data, dict) or not isinstance(data.get("models"), list):
        return False
    expected = _canonical(model)
    found = False
    for row in data["models"]:
        if not isinstance(row, dict):
            continue
        name = row.get("name") or row.get("model")
        if isinstance(name, str) and _canonical(name) == expected:
            if local_only and _remote(row, expected):
                return False
            found = True
    return found


def local_request_options():
    """Local prompts must not follow redirects or use environment proxy settings."""
    return {"allow_redirects": False, "proxies": {"http": "", "all": ""}}


_TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*(?:/[A-Za-z0-9][A-Za-z0-9_.-]*)*(?::[A-Za-z0-9_.-]+)?")
_session_model = None
_reasoning_model = None


def active_model():
    return _session_model or MODEL_NAME


def _discover():
    """OpenJarvis-style discovery, restricted to the fixed local Ollama endpoint."""
    response = requests.get(f"{OLLAMA_BASE}/api/tags", timeout=1.5, **local_request_options())
    if response.status_code != 200:
        raise ValueError("Unexpected model list response")
    data = response.json()
    if not isinstance(data, dict) or not isinstance(data.get("models"), list) or len(data["models"]) > 1000:
        raise ValueError("Invalid model inventory")
    return data


def _local_tags(data):
    tags = {}
    excluded = set()
    for row in data["models"]:
        if not isinstance(row, dict):
            continue
        name = row.get("name") or row.get("model")
        if not isinstance(name, str) or len(name) > 128:
            continue
        key = _canonical(name)
        if _remote(row, key) or key in tags:
            excluded.add(key)
            tags.pop(key, None)
        elif key not in excluded and _TAG.fullmatch(name) and name == redact(name):
            tags[key] = (name, row.get("digest"))
    return tags


def model_status(requested=None, *, reasoning=False):
    """Discover installed tags and allow an explicit, session-only selection."""
    global _session_model, _available_cache, _reasoning_model
    if command_cancelled():
        return cancelled_result()
    if reasoning and requested is None:
        denied = check_action("select_local_model", "Clear the session reasoning model and use only the primary model?")
        if denied is not None:
            return denied
        _reasoning_model = None
        return {"success": True, "status": "model_selected", "message": "Reasoning model cleared."}
    if requested is not None and not config.LOCAL_MODELS_ONLY:
        return {"success": False, "status": "unavailable",
                "message": "Use local model mode to select a session model. Configured mode retains its provider order."}
    try:
        tags = _local_tags(_discover())
        if command_cancelled():
            return cancelled_result()
        if requested is None:
            selected = active_model()
            present = _canonical(selected) in tags
            listing = ", ".join(name for name, _ in list(tags.values())[:12]) or "none"
            mode = "local only" if config.LOCAL_MODELS_ONLY else "configured providers"
            reason = "off"
            if _reasoning_model and config.LOCAL_MODELS_ONLY:
                reason = _reasoning_model[0]
                if tags.get(_canonical(reason)) != _reasoning_model:
                    reason += " (missing or changed, using primary)"
            return {"success": True, "status": "model_inventory",
                    "message": f"Mode — {mode}. Ollama tag {redact(selected)[:128]} "
                               f"({'installed' if present else 'missing or remote'}). "
                               f"Reasoning model — {reason}. Local tags — {listing}. Generation was not tested.",
                    "installed": present, "count": len(tags)}
        candidate = tags.get(_canonical(requested))
        if not candidate:
            return {"success": False, "status": "missing_model",
                    "message": "Choose an exact installed local tag from AI status."}
        name, digest = candidate
        purpose = "more complex conversation questions, with the primary as fallback" if reasoning else "primary local AI"
        if reasoning and (not isinstance(digest, str) or not digest):
            return {"success": False, "status": "unavailable", "message": "Ollama did not provide a model digest."}
        denied = check_action("select_local_model", ApprovalPreview(
            f"Use this model for {purpose} until JARVIS exits? Review Show Details.", name))
        if denied is not None:
            return denied
        if _local_tags(_discover()).get(_canonical(name)) != (name, digest):
            return {"success": False, "status": "target_changed", "message": "The model changed. Check AI status again."}
        if command_cancelled():
            return cancelled_result()
        if reasoning:
            _reasoning_model = (name, digest)
            return {"success": True, "status": "model_selected",
                    "message": f"Selected {name} for more complex local questions until exit."}
        _session_model = name
        _available_cache = None
        return {"success": True, "status": "model_selected", "message": f"Selected {name} until JARVIS exits."}
    except (requests.RequestException, ValueError):
        return {"success": False, "status": "unavailable",
                "message": "Cannot read the local model list. Start Ollama and check ollama list."}


def routing_enabled():
    return config.LOCAL_MODELS_ONLY and _reasoning_model is not None


def completed_response(resp):
    if resp.status_code != 200:
        raise ValueError("Unexpected Ollama response status.")
    data = resp.json()
    if not isinstance(data, dict) or "error" in data:
        raise ValueError("Invalid Ollama response.")
    check_text_completion(data.get("done_reason"))
    if data.get("done") is not True:
        raise ValueError("Ollama returned an incomplete response.")
    return data


class OllamaProvider(AIProvider):
    @property
    def name(self) -> str:
        return "Ollama"

    def is_available(self) -> bool:
        global _available_cache
        model = active_model()
        key = (OLLAMA_BASE, model, config.LOCAL_MODELS_ONLY)
        cached = _available_cache
        if cached and cached[0] == key and time.monotonic() < cached[1]:
            return cached[2]
        try:
            ok = _has_model(_discover(), model, config.LOCAL_MODELS_ONLY)
        except (requests.RequestException, ValueError):
            ok = False
        _available_cache = (key, time.monotonic() + (_CACHE_TTL if ok else _RETRY_TTL), ok)
        if not ok:
            logger.debug("[AI] Ollama or the requested model is unavailable.")
        return ok

    def generate_command(self, system_prompt: str, context: str, user_input: str) -> Dict[str, Any]:
        if not self.is_available():
            raise ValueError(f"Provider {self.name} is not reachable.")

        logger.info(f"[AI] Attempting {self.name} ({active_model()} - High Resource Usage)...")
        check_provider_stop()
        payload = {
            "model": active_model(),
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"{context}\n\nUser: {user_input}"},
            ],
            "stream": False,
        }
        
        try:
            resp = requests.post(OLLAMA_URL, json=payload, timeout=LOCAL_PLANNER_TIMEOUT,
                                 **local_request_options())
            resp.raise_for_status()
            output = completed_response(resp).get("message", {}).get("content", "").strip()
            parsed = _safe_json_extract(output)
            if _valid_command_response(parsed):
                logger.info(f"[AI] {self.name} ({active_model()}) successful.")
                return _validate_steps(parsed)
            raise ValueError(f"{self.name} output was not a valid structured command or explanation.")
        except Exception as e:
            logger.warning("[AI] %s failed (%s)", self.name, type(e).__name__)
            raise

    def query(self, system_msg: str, prompt: str) -> str:
        return self._query_chat(system_msg, prompt)

    def query_json(self, system_msg: str, prompt: str, schema: dict) -> str:
        return self._query_chat(system_msg, prompt, schema)

    def routed_answer(self, system_msg, prompt):
        """Route only conversational replies. Recheck the optional tag before sending a question."""
        from brain.query_routing import score_complexity
        if not config.LOCAL_MODELS_ONLY:
            raise ValueError("Local routing requires local mode")
        assessment = score_complexity(prompt)
        model = None
        reason = _reasoning_model
        fallback = False
        if reason and assessment.score >= 0.30:
            check_provider_stop()
            try:
                local = _local_tags(_discover())
            except (requests.RequestException, ValueError):
                local = {}
            if local.get(_canonical(reason[0])) == reason:
                model = reason[0]
            else:
                fallback = True
        answer = self._query_chat(system_msg, prompt, selected=model, budget=assessment.budget)
        return answer, {"model": redact(model or active_model())[:128], "tier": assessment.tier,
                        "budget": assessment.budget, "fallback": fallback}

    def _query_chat(self, system_msg: str, prompt: str, schema: dict | None = None,
                    *, selected=None, budget=None) -> str:
        if selected is None and not self.is_available():
            raise ValueError(f"Provider {self.name} is not reachable.")

        check_provider_stop()
        payload = {
            "model": selected or active_model(),
            "messages": [
                {"role": "system", "content": system_msg},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
        }
        if budget is not None:
            payload["options"] = {"num_predict": budget}
        if schema is not None:
            payload.update(format=schema, options={"temperature": PLANNING_TEMP, "num_predict": 384})
        timeout = LOCAL_PLANNER_TIMEOUT if schema is not None else NORMAL_TIMEOUT + 2
        resp = requests.post(OLLAMA_URL, json=payload, timeout=timeout, **local_request_options())
        if schema is not None and resp.status_code == 400 and "format" in resp.text.lower():
            check_provider_stop()
            resp = requests.post(OLLAMA_URL, json={**payload, "format": "json"}, timeout=timeout,
                                 **local_request_options())
        if resp.status_code == 200:
            return completed_response(resp).get("message", {}).get("content", "").strip()
        raise ValueError(f"{self.name} local request failed.")
