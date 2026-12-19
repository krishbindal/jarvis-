from typing import Dict, Any
import time
import config
import requests
from utils.logger import get_logger
from core.command_control import check_provider_stop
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


def _has_model(data, model, local_only):
    """Check the requested tag, never silently switch to a different model."""
    if not model.strip() or not isinstance(data, dict) or not isinstance(data.get("models"), list):
        return False
    expected = _canonical(model)
    if local_only and any(part.endswith("-cloud") or part == "cloud" for part in expected.split(":")):
        return False
    for row in data["models"]:
        if not isinstance(row, dict):
            continue
        name = row.get("name") or row.get("model")
        if isinstance(name, str) and _canonical(name) == expected:
            return not (local_only and (row.get("remote_host") or row.get("remote_model")))
    return False


def local_request_options():
    """Local prompts must not follow redirects or use environment proxy settings."""
    return {"allow_redirects": False, "proxies": {"http": "", "all": ""}}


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
        key = (OLLAMA_BASE, MODEL_NAME, config.LOCAL_MODELS_ONLY)
        cached = _available_cache
        if cached and cached[0] == key and time.monotonic() < cached[1]:
            return cached[2]
        try:
            resp = requests.get(f"{OLLAMA_BASE}/api/tags", timeout=1.5, **local_request_options())
            ok = resp.status_code == 200 and _has_model(resp.json(), MODEL_NAME, config.LOCAL_MODELS_ONLY)
        except (requests.RequestException, ValueError):
            ok = False
        _available_cache = (key, time.monotonic() + (_CACHE_TTL if ok else _RETRY_TTL), ok)
        if not ok:
            logger.debug("[AI] Ollama or the requested model is unavailable.")
        return ok

    def generate_command(self, system_prompt: str, context: str, user_input: str) -> Dict[str, Any]:
        if not self.is_available():
            raise ValueError(f"Provider {self.name} is not reachable.")

        logger.info(f"[AI] Attempting {self.name} ({MODEL_NAME} - High Resource Usage)...")
        check_provider_stop()
        payload = {
            "model": MODEL_NAME,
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
                logger.info(f"[AI] {self.name} ({MODEL_NAME}) successful.")
                return _validate_steps(parsed)
            raise ValueError(f"{self.name} output was not a valid structured command or explanation.")
        except Exception as e:
            logger.warning("[AI] %s failed (%s)", self.name, type(e).__name__)
            raise

    def query(self, system_msg: str, prompt: str) -> str:
        return self._query_chat(system_msg, prompt)

    def query_json(self, system_msg: str, prompt: str, schema: dict) -> str:
        return self._query_chat(system_msg, prompt, schema)

    def _query_chat(self, system_msg: str, prompt: str, schema: dict | None = None) -> str:
        if not self.is_available():
            raise ValueError(f"Provider {self.name} is not reachable.")

        check_provider_stop()
        payload = {
            "model": MODEL_NAME,
            "messages": [
                {"role": "system", "content": system_msg},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
        }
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
