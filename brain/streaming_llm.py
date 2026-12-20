from __future__ import annotations

"""Low-latency streaming helpers for local/edge LLM responses."""

import json
import config
from core.privacy import sanitized
import logging
from typing import Generator, Iterable, List, Optional

import requests
try:
    from groq import Groq  # type: ignore
except Exception:  # noqa: BLE001
    Groq = None

from brain.providers.ollama import active_model, OllamaProvider, local_request_options
from config import GROQ_API_KEY
from utils.logger import get_logger

logger = get_logger(__name__)

OLLAMA_CHAT_URL = "http://localhost:11434/api/chat"


def _stream_ollama(messages: List[dict]) -> Generator[str, None, None]:
    """Yield tokens from a local Ollama chat stream."""
    if config.LOCAL_MODELS_ONLY and not OllamaProvider().is_available():
        return
    try:
        resp = requests.post(
            OLLAMA_CHAT_URL,
            json={"model": active_model(), "messages": messages, "stream": True},
            stream=True,
            timeout=10,
            **local_request_options(),
        )
        with resp:
            if resp.status_code != 200:
                return
            for raw in resp.iter_lines():
                if not raw:
                    continue
                try:
                    data = json.loads(raw.decode("utf-8"))
                except Exception:
                    continue
                token = data.get("message", {}).get("content") or data.get("response")
                if token:
                    yield token
                if data.get("done"):
                    break
    except Exception as exc:  # noqa: BLE001
        logger.warning("[STREAM] Ollama stream failed (%s)", type(exc).__name__)


def _stream_groq(messages: List[dict]) -> Generator[str, None, None]:
    """Yield tokens from Groq streaming as a fallback."""
    if not GROQ_API_KEY or Groq is None:
        return
    try:
        client = Groq(api_key=GROQ_API_KEY, timeout=10.0)
        stream = client.chat.completions.create(
            model="llama-3.1-8b-instant",
            messages=messages,
            temperature=0.2,
            stream=True,
        )
        for chunk in stream:
            delta = chunk.choices[0].delta
            token = delta.content or ""
            if token:
                yield token
    except Exception as exc:  # noqa: BLE001
        logger.warning("[STREAM] Groq stream failed (%s)", type(exc).__name__)


def stream_response(user_prompt: str, system_prompt: Optional[str] = None) -> Generator[str, None, None]:
    """
    Stream a short response with preference for local Ollama, then Groq.

    This is intentionally lightweight to keep perceived latency low while
    narrating progress back to the UI and TTS layers.
    """
    messages: List[dict] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_prompt})

    messages = sanitized(messages)
    # Try local first — track whether it yielded anything
    yielded = False
    for token in _stream_ollama(messages):
        yielded = True
        yield token

    # Only fall back to Groq if Ollama yielded nothing
    if not yielded and not config.LOCAL_MODELS_ONLY and GROQ_API_KEY:
        for token in _stream_groq(messages):
            yield token
