"""Configuration defaults for JARVIS-X - Dexter Copilot."""

import os
try:
    from dotenv import load_dotenv  # type: ignore
except Exception:  # noqa: BLE001
    def load_dotenv(*_args, **_kwargs):
        return False

# Load environment variables from .env file
load_dotenv()

def _env_int(name: str, default: int, low: int | None = None, high: int | None = None) -> int:
    """Parse bounded integers with a useful configuration error."""
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc
    if low is not None and value < low:
        raise ValueError(f"{name} must be at least {low}, got {value}")
    if high is not None and value > high:
        raise ValueError(f"{name} must be at most {high}, got {value}")
    return value


# Clap detection
CLAP_THRESHOLD = 0.35
CLAP_MIN_GAP_S = 0.5
CLAP_MAX_GAP_S = 1.0
CLAP_COOLDOWN_S = 2.5
CLAP_CALIBRATION_S = 2.0

# Voice
WAKE_WORD = os.getenv("WAKE_WORD", "jarvis")
WAKE_MODEL_NAME = os.getenv("WAKE_MODEL_NAME", "hey jarvis")
VOICE_MODEL_PATH = os.getenv("VOICE_MODEL_PATH", "voice/model")

# AI Models
MODEL_NAME = os.getenv("MODEL_NAME", "llama3")
LOCAL_PLANNER_TIMEOUT = _env_int("JARVIS_LOCAL_PLANNER_TIMEOUT", 8, 1, 120)
AGENT_DISPATCH_BUDGET = _env_int("JARVIS_AGENT_DISPATCH_BUDGET", 15, 1, 300)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")

# n8n Integration
N8N_WEBHOOK_URL = os.getenv("N8N_WEBHOOK_URL", "http://localhost:5678/webhook/action")
N8N_NOTIFY_HOST = os.getenv("N8N_NOTIFY_HOST", "127.0.0.1")  # Loopback only by default
N8N_NOTIFY_PORT = _env_int("N8N_NOTIFY_PORT", 5001, 1, 65535)  # Internal port for n8n to JARVIS communication
# Shared secret required to accept inbound notifications. Empty => server disabled.
N8N_NOTIFY_TOKEN = os.getenv("N8N_NOTIFY_TOKEN", "")

SAFE_DIRECTORIES = [
    os.path.expanduser("~/Downloads"),
    os.path.expanduser("~/Desktop"),
    os.path.expanduser("~/Documents"),
]
REQUEST_TIMEOUT = 10


def _env_flag(name: str, default: bool = False) -> bool:
    """Parse a boolean environment flag (1/true/yes/on)."""
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


# This setting governs built-in model requests, not browser or other network tools.
_model_mode = os.getenv("JARVIS_MODEL_MODE", "configured").strip().lower()
if _model_mode not in {"configured", "local"}:
    raise ValueError("JARVIS_MODEL_MODE must be configured or local.")
LOCAL_MODELS_ONLY = _model_mode == "local"
if LOCAL_MODELS_ONLY:
    GROQ_API_KEY = GEMINI_API_KEY = ""

# Security controls (opt-in for dangerous capabilities)
# When False, file operations are confined to SAFE_DIRECTORIES.
ALLOW_UNRESTRICTED_FS = _env_flag("JARVIS_ALLOW_UNRESTRICTED_FS", False)
# When False, LLM-generated / dynamic code is NOT executed automatically.
ALLOW_CODE_EXECUTION = _env_flag("JARVIS_ALLOW_CODE_EXECUTION", False)
# Separately opt in to model-generated Python scripts (not a security sandbox).
ALLOW_MODEL_CODE_EXECUTION = _env_flag("JARVIS_ALLOW_MODEL_CODE_EXECUTION", False)
# Allow only staging model-written skills for human review; never auto-load.
ENABLE_SKILL_GENERATION = _env_flag("JARVIS_ENABLE_SKILL_GENERATION", False)
# Start clipboard polling only when a clipboard feature is enabled.
ENABLE_CLIPBOARD_MONITOR = _env_flag("JARVIS_ENABLE_CLIPBOARD_MONITOR", False)
# When False, auto pip-install of missing modules is disabled.
ALLOW_AUTO_PIP = _env_flag("JARVIS_ALLOW_AUTO_PIP", False)
# Separate, explicit data-sharing permissions; API credentials alone never grant consent.
ALLOW_CLOUD_TTS = not LOCAL_MODELS_ONLY and _env_flag("JARVIS_ALLOW_CLOUD_TTS", False)
ALLOW_CLOUD_STT = not LOCAL_MODELS_ONLY and _env_flag("JARVIS_ALLOW_CLOUD_STT", False)
ALLOW_CLOUD_VISION = not LOCAL_MODELS_ONLY and _env_flag("JARVIS_ALLOW_CLOUD_VISION", False)
ALLOW_CLOUD_CLIPBOARD = not LOCAL_MODELS_ONLY and _env_flag("JARVIS_ALLOW_CLOUD_CLIPBOARD", False)
REMEMBER_CLIPBOARD = _env_flag("JARVIS_REMEMBER_CLIPBOARD", False)
ALLOW_LOCAL_CAMERA = _env_flag("JARVIS_ALLOW_LOCAL_CAMERA", False)
ALLOW_LOCAL_SCREEN_SNAPSHOTS = _env_flag("JARVIS_ALLOW_LOCAL_SCREEN_SNAPSHOTS", False)
LOG_COMMAND_TEXT = _env_flag("JARVIS_LOG_COMMAND_TEXT", False)

# Downloads
DOWNLOAD_DIR = os.getenv("JARVIS_DOWNLOAD_DIR", os.path.expanduser("~/Downloads"))
MAX_DOWNLOAD_BYTES = _env_int("JARVIS_MAX_DOWNLOAD_BYTES", 500 * 1024 * 1024, 1)  # 500 MB

# Communication (Gmail Defaults)
EMAIL_USER = os.getenv("EMAIL_USER", "your-email@gmail.com")
EMAIL_PASS = os.getenv("EMAIL_PASS", "")  # Use App Password
SMTP_SERVER = os.getenv("SMTP_SERVER", "smtp.gmail.com")
SMTP_PORT = _env_int("SMTP_PORT", 587, 1, 65535)

# Logging
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

# Background services are opt-in: vision/filing can access personal data.
ENABLE_BACKGROUND_VISION = _env_flag("JARVIS_ENABLE_BACKGROUND_VISION", False)
ENABLE_PROACTIVE = _env_flag("JARVIS_ENABLE_PROACTIVE", False)
ENABLE_AUTONOMY = _env_flag("JARVIS_ENABLE_AUTONOMY", False)
ENABLE_FILE_ORGANIZER = _env_flag("JARVIS_ENABLE_FILE_ORGANIZER", False)
ENABLE_KNOWLEDGE_INDEXER = _env_flag("JARVIS_ENABLE_KNOWLEDGE_INDEXER", False)
KNOWLEDGE_DIR = os.getenv("JARVIS_KNOWLEDGE_DIR", "").strip() or "~/Documents/JarvisNotes"
ENABLE_SENTINEL = _env_flag("JARVIS_ENABLE_SENTINEL", False)
ENABLE_SYSTEM_MONITOR = _env_flag("JARVIS_ENABLE_SYSTEM_MONITOR", False)
ENABLE_MCP_HUB = _env_flag("JARVIS_ENABLE_MCP_HUB", False)
