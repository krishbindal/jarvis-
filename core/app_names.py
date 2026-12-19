"""Canonical application names used for launch context and close requests."""

SITE_SHORTCUTS = {
    "youtube":   "https://www.youtube.com",
    "google":    "https://www.google.com",
    "github":    "https://www.github.com",
    "gmail":     "https://mail.google.com",
    "reddit":    "https://www.reddit.com",
    "twitter":   "https://www.twitter.com",
    "x":         "https://www.x.com",
    "instagram": "https://www.instagram.com",
    "facebook":  "https://www.facebook.com",
    "linkedin":  "https://www.linkedin.com",
    "whatsapp":  "https://web.whatsapp.com",
    "spotify":   "https://open.spotify.com",
    "netflix":   "https://www.netflix.com",
    "amazon":    "https://www.amazon.com",
    "chatgpt":   "https://chat.openai.com",
    "stackoverflow": "https://stackoverflow.com",
    "wikipedia": "https://www.wikipedia.org",
    "twitch":    "https://www.twitch.tv",
}

BROWSER_APPS = frozenset({"chrome", "msedge", "firefox", "brave", "opera"})

_APP_MAP = {
    "google chrome": "chrome",
    "microsoft edge": "msedge",
    "mozilla firefox": "firefox",
    "chrome":   "chrome",
    "edge":     "msedge",
    "firefox":  "firefox",
    "brave":    "brave",
    "opera":    "opera",
    "vscode":   "code",
    "vs code":  "code",
    "visual studio code": "code",
    "notepad":  "notepad",
    "notepad++": "notepad++",
    "explorer": "explorer",
    "file explorer": "explorer",
    "cmd":      "cmd",
    "terminal": "wt",
    "powershell": "powershell",
    "word":     "winword",
    "excel":    "excel",
    "powerpoint": "powerpnt",
    "discord":  "discord",
    "spotify":  "spotify",
    "steam":    "steam",
    "vlc":      "vlc",
    "obs":      "obs64",
    "task manager": "taskmgr",
    "calculator": "calc",
    "settings": "ms-settings:",
    "paint":    "mspaint",
}

def resolve_app(app_name: str) -> str:
    return _APP_MAP.get(app_name.lower().strip(), app_name.lower().strip())


def is_known_app(name: str) -> bool:
    return name in _APP_MAP or name in _APP_MAP.values()


def app_operand(target: str) -> str:
    """Remove legacy app field prefixes before checking or dispatching a target."""
    target = target.strip()
    for prefix in ("name=", "app="):
        if target.lower().startswith(prefix):
            return target[len(prefix):].strip("'\" ")
    return target
