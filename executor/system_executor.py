from __future__ import annotations

"""File system executor with safety checks."""

import os
import re
import shutil
import subprocess
import sys
import difflib
from pathlib import Path
from typing import Dict, List

from core.target_safety import authorize_open_target
from config import SAFE_DIRECTORIES, ALLOW_UNRESTRICTED_FS
from executor.atomic_files import copy_file_no_overwrite, move_file_no_overwrite, SourceRemovalError, StagingVerificationError
from utils.logger import get_logger

from executor.desktop_input import get_desktop_input

logger = get_logger(__name__)

IS_WINDOWS = os.name == "nt"


class UnsafePathError(PermissionError):
    """Raised when a file operation targets a path outside the allow-list."""


def _allowed_roots() -> List[Path]:
    roots = []
    for p in SAFE_DIRECTORIES:
        try:
            roots.append(Path(p).expanduser().resolve())
        except Exception:  # noqa: BLE001
            continue
    return roots


def _is_safe(path: Path) -> bool:
    """Return True only if `path` is inside an allowed root (unless unrestricted)."""
    if ALLOW_UNRESTRICTED_FS:
        return True
    try:
        resolved = path.expanduser().resolve()
    except Exception:  # noqa: BLE001
        return False
    for root in _allowed_roots():
        try:
            resolved.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def _safe_path(raw: str) -> Path:
    """Resolve a path and enforce the allow-list."""
    resolved = Path(raw).expanduser().resolve()
    if not _is_safe(resolved):
        raise UnsafePathError(
            f"Path '{resolved}' is outside the allowed directories. "
            f"Set JARVIS_ALLOW_UNRESTRICTED_FS=1 to override."
        )
    return resolved


def default_directory() -> Path:
    roots = _allowed_roots()
    if roots:
        return roots[0]
    return Path.home()


def _native_open(target: str) -> None:
    """Open a file/URL/URI with the OS default handler without a shell.

    Uses ShellExecute-style launching so `target` is never parsed by a shell,
    eliminating command-injection via metacharacters.
    """
    if IS_WINDOWS:
        os.startfile(target)  # type: ignore[attr-defined]  # noqa: B606
    elif sys.platform == "darwin":
        subprocess.run(["open", target], check=True)
    else:
        subprocess.run(["xdg-open", target], check=True)


def list_files(path: str) -> Dict:
    try:
        target_path = path or str(default_directory())
        target = _safe_path(target_path)
        if not target.exists() or not target.is_dir():
            return {"success": False, "status": "error", "message": f"Not a directory: {target}"}
        logger.info("Listing files in %s", target)
        items = sorted([p.name for p in target.iterdir()])
        preview = ", ".join(items[:5])
        suffix = "" if not preview else f": {preview}"
        return {
            "success": True,
            "status": "success",
            "message": f"Found {len(items)} items in {target}{suffix}",
            "data": items,
            "output": items,
        }
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "status": "error", "message": str(exc)}


def create_folder(name: str, path: str | None = None) -> Dict:
    try:
        base = _safe_path(path or str(default_directory()))
        target = (base / name).resolve()
        if not _is_safe(target):
            raise ValueError(f"Path not allowed: {target}")
        target.mkdir(parents=True, exist_ok=True)
        if not target.is_dir():
            return {"success": False, "status": "verification_failed",
                    "message": "Folder creation returned but the directory was not found."}
        logger.info("Folder verified at %s", target)
        return {"success": True, "status": "success", "message": f"Folder ensured at {target}", "output": str(target)}
    except Exception as exc:  # noqa: BLE001
        logger.error("Create folder failed for %s in %s: %s", name, path, exc)
        return {"success": False, "status": "error", "message": str(exc)}


def delete_file(path: str) -> Dict:
    try:
        target = _safe_path(path)
        if not target.exists():
            return {"success": False, "status": "error", "message": f"File not found: {target}"}
        if target.is_dir():
            return {"success": False, "status": "error", "message": "Refusing to delete directory."}
        target.unlink()
        if target.exists():
            return {"success": False, "status": "verification_failed",
                    "message": "Delete operation returned but the file still exists."}
        logger.info("Deleted file %s", target)
        return {"success": True, "status": "success", "message": f"Deleted {target}", "output": str(target)}
    except Exception as exc:  # noqa: BLE001
        logger.error("Delete file failed for %s: %s", path, exc)
        return {"success": False, "status": "error", "message": str(exc)}


def move_file(src: str, dest: str) -> Dict:
    try:
        source_path = _safe_path(src)
        dest_path = _safe_path(dest)
        if dest_path.is_dir():
            dest_path = dest_path / source_path.name
        dest_path = dest_path.resolve()
        if not _is_safe(dest_path):
            raise UnsafePathError(f"Destination is outside allowed directories: {dest_path}")
        if not source_path.is_file():
            return {"success": False, "status": "unsupported",
                    "message": "Move supports regular files only; directories were not moved."}
        if dest_path.exists() or source_path == dest_path:
            return {"success": False, "status": "already_exists",
                    "message": "Move refused: destination exists or matches source; no files were overwritten."}
        try:
            move_file_no_overwrite(source_path, dest_path)
        except FileExistsError:
            return {"success": False, "status": "already_exists",
                    "message": "A second writer created the destination; no existing file was overwritten."}
        except SourceRemovalError:
            return {"success": False, "status": "partial",
                    "message": "Destination published but removing source failed; both files may exist."}
        if source_path.exists() or not dest_path.is_file():
            return {"success": False, "status": "verification_failed",
                    "message": "Move returned without a file at the destination."}
        logger.info("Moved %s to %s", source_path, dest_path)
        return {"success": True, "status": "success", "message": f"Moved to {dest_path}", "output": str(dest_path)}
    except Exception as exc:  # noqa: BLE001
        logger.error("Move file failed from %s to %s: %s", src, dest, exc)
        return {"success": False, "status": "error", "message": str(exc)}


def copy_file(src: str, dest: str) -> Dict:
    try:
        source_path = _safe_path(src)
        dest_path = _safe_path(dest)
        if dest_path.is_dir():
            dest_path = dest_path / source_path.name
        dest_path = dest_path.resolve()
        if not _is_safe(dest_path):
            raise UnsafePathError(f"Destination is outside allowed directories: {dest_path}")
        if not source_path.is_file():
            return {"success": False, "status": "error", "message": "Copy source is not an existing file."}
        if dest_path.exists() or source_path == dest_path:
            return {"success": False, "status": "already_exists",
                    "message": "Copy refused: destination exists or matches source; no files were overwritten."}
        try:
            copy_file_no_overwrite(source_path, dest_path)
        except FileExistsError:
            return {"success": False, "status": "already_exists",
                    "message": "A second writer created the destination; no existing file was overwritten."}
        except StagingVerificationError:
            return {"success": False, "status": "verification_failed",
                    "message": "Staged copy did not match the source; no file was published."}
        if not dest_path.is_file() or dest_path.stat().st_size != source_path.stat().st_size:
            return {"success": False, "status": "verification_failed",
                    "message": "Copy returned without a matching destination file size."}
        logger.info("Copied %s to %s", source_path, dest_path)
        return {"success": True, "status": "success", "message": f"Copied to {dest_path}", "output": str(dest_path)}
    except Exception as exc:  # noqa: BLE001
        logger.error("Copy file failed from %s to %s: %s", src, dest, exc)
        return {"success": False, "status": "error", "message": str(exc)}


def rename_file(path: str, new_name: str) -> Dict:
    try:
        source = _safe_path(path)
        if not isinstance(new_name, str) or new_name in ("", ".", "..") or "/" in new_name or "\\" in new_name:
            return {"success": False, "status": "invalid_name", "message": "A single safe filename is required."}
        dest = source.with_name(new_name)
        if not _is_safe(dest):
            raise ValueError(f"Path not allowed: {dest}")
        if not source.is_file():
            return {"success": False, "status": "unsupported",
                    "message": "Rename supports regular files only; directories were not moved."}
        if dest.exists() or source == dest:
            return {"success": False, "status": "already_exists",
                    "message": "Rename refused: destination already exists; no files were overwritten."}
        try:
            move_file_no_overwrite(source, dest)
        except FileExistsError:
            return {"success": False, "status": "already_exists",
                    "message": "A second writer created the destination; no existing file was overwritten."}
        except SourceRemovalError:
            return {"success": False, "status": "partial",
                    "message": "Destination published but source removal failed; both files may exist."}
        if source.exists() or not dest.is_file():
            return {"success": False, "status": "verification_failed",
                    "message": "Rename returned but the destination was not found."}
        logger.info("Renamed %s to %s", source, dest)
        return {
            "success": True,
            "status": "success",
            "message": f"Renamed to {dest.name}",
            "data": str(dest),
            "output": str(dest),
        }
    except Exception as exc:  # noqa: BLE001
        logger.error("Rename file failed for %s to %s: %s", path, new_name, exc)
        return {"success": False, "status": "error", "message": str(exc)}


def search_file(name: str, root_path: str = "") -> Dict:
    """Fast recursive search using Windows native 'where' command."""
    try:
        # Phase 16: Optimization for low-end PCs
        # Default to user profile to avoid scanning System32/Program Files
        search_root = os.environ.get("USERPROFILE") or str(Path.home())
        if root_path:
            search_root = str(_safe_path(root_path))

        logger.info("[SYSTEM] Fast-searching for '%s' in %s", name, search_root)

        if IS_WINDOWS:
            # 'where /r <path> <pattern>' is much faster than python's rglob.
            # Passed as an argument list (no shell) to avoid command injection.
            result = subprocess.run(
                ["where", "/r", search_root, f"*{name}*"],
                capture_output=True, text=True, timeout=20,
            )
            matches = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        else:
            matches = [str(p) for p in Path(search_root).rglob(f"*{name}*")]
        matches = matches[:25] # Limit results for UI clarity

        if not matches:
             return {"success": True, "status": "success", "message": f"Sir, I couldn't find any files matching '{name}'.", "output": "No matches."}

        preview = ", ".join([Path(m).name for m in matches[:5]])
        suffix = f": {preview}" if preview else ""
        
        return {
            "success": True,
            "status": "success",
            "message": f"Found {len(matches)} match(es){suffix}",
            "data": matches,
            "output": matches,
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "status": "timeout", "message": "Search took too long. Try a more specific name."}
    except Exception as exc:
        logger.error("[SYSTEM] Search failed: %s", exc)
        return {"success": False, "status": "error", "message": str(exc)}


def file_info(path: str) -> Dict:
    try:
        target = _safe_path(path)
        if not target.exists():
            return {"success": False, "status": "error", "message": f"Path not found: {target}"}
        stat = target.stat()
        info = {
            "path": str(target),
            "size": stat.st_size,
            "modified": stat.st_mtime,
            "is_dir": target.is_dir(),
            "is_file": target.is_file(),
        }
        logger.info("Retrieved file info for %s", target)
        return {"success": True, "status": "success", "message": "File info retrieved.", "data": info, "output": info}
    except Exception as exc:  # noqa: BLE001
        logger.error("File info failed for %s: %s", path, exc)
        return {"success": False, "status": "error", "message": str(exc)}


def execute_file_command(action: str, target: str, extra: dict | None = None) -> Dict:
    extra = extra or {}
    if action == "list_files":
        logger.execution(f"list_files -> {target}")
        return list_files(target)
    if action == "create_folder":
        logger.execution(f"create_folder -> {target}")
        return create_folder(target, extra.get("path"))
    if action == "delete_file":
        logger.execution(f"delete_file -> {target}")
        return delete_file(target)
    if action == "move_file":
        logger.execution(f"move_file -> {target} (src: {extra.get('source')})")
        return move_file(extra.get("source", ""), target)
    if action == "copy_file":
        logger.execution(f"copy_file -> {target} (src: {extra.get('source')})")
        return copy_file(extra.get("source", ""), target)
    if action == "rename_file":
        logger.execution(f"rename_file -> {target} (to: {extra.get('new_name')})")
        return rename_file(target, extra.get("new_name", ""))
    if action == "search_file":
        logger.execution(f"search_file -> {target}")
        return search_file(target, extra.get("root_path", ""))
    if action == "file_info":
        logger.execution(f"file_info -> {target}")
        return file_info(target)
    if action == "open_app":
        logger.execution(f"open_app -> {target}")
        return open_app(target)
    if action == "kill_process":
        logger.execution(f"kill_process -> {target}")
        return kill_process(target)
    return {"success": False, "message": f"Unsupported action: {action}"}


def kill_process(target: str) -> Dict:
    """Request termination of processes with the specified name."""
    if not target:
        return {"success": False, "status": "error", "message": "No process name specified."}

    target_clean = target.strip()
    if IS_WINDOWS:
        target_clean = target_clean.lower().removesuffix(".exe")
    
    # Safety: Do not kill explorer.exe unless the user is very specific, 
    # as it restarts the taskbar/desktop and looks like a crash.
    if target_clean == "explorer":
        return {"success": False, "status": "protected", "message": "Sir, I cannot terminate Explorer as it would crash the Windows shell."}

    # Only allow a plain process name (letters, digits, _, -, .) to reach the OS.
    if not re.fullmatch(r"[A-Za-z0-9_.\- ]+", target_clean):
        return {"success": False, "status": "error", "message": "Invalid process name."}

    logger.info("Jarvis is terminating process: %s", target_clean)

    try:
        if IS_WINDOWS:
            # Argument list (no shell) => no command injection.
            result = subprocess.run(
                ["taskkill", "/F", "/IM", f"{target_clean}.exe", "/T"],
                capture_output=True, text=True,
            )
            if result.returncode == 0:
                return {"success": True, "status": "success", "message": f"Sir, I have terminated {target_clean}.", "output": result.stdout}
            if "not found" in result.stderr.lower():
                result_alt = subprocess.run(
                    ["taskkill", "/F", "/IM", target_clean, "/T"],
                    capture_output=True, text=True,
                )
                if result_alt.returncode == 0:
                    return {"success": True, "status": "success", "message": f"Sir, I have terminated {target_clean}.", "output": result_alt.stdout}
                return {"success": False, "status": "not_running", "message": f"Sir, {target_clean} is not currently running.", "output": result.stderr}
            return {"success": False, "status": "error", "message": f"Failed to kill {target_clean}: {result.stderr}", "output": result.stderr}
        else:
            result = subprocess.run(["pkill", "-x", "--", target_clean.replace(".", r"\.")], capture_output=True, text=True)
            if result.returncode == 0:
                return {"success": True, "status": "success", "message": f"Termination signal sent to {target_clean}.", "output": result.stdout}
            if result.returncode == 1:
                return {"success": False, "status": "unconfirmed", "message": f"No matching process was signalled for {target_clean}.", "output": result.stderr}
            return {"success": False, "status": "error", "message": "Process termination request failed.", "output": result.stderr}
    except Exception as exc:
        return {"success": False, "status": "error", "message": str(exc)}


def open_app(target: str) -> Dict:
    is_url = isinstance(target, str) and target.strip().lower().startswith(("http://", "https://"))
    denied = authorize_open_target(target, "url" if is_url else "file")
    if denied is not None:
        return denied
    target = target.strip()
    # Pass explicit targets through verbatim. App-name matching is for names only.
    if is_url or "/" in target or "\\" in target or Path(target).is_file():
        try:
            _native_open(target)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"success": False, "status": "error", "message": str(exc)}
        return {"success": True, "status": "success", "app_used": None,
                "message": "System handler accepted the launch request.", "output": target}
    target_lower = target.lower()

    # Phase 16: Native Start Menu trigger
    if target_lower == "start" or target_lower == "start menu":
        logger.info("[SYSTEM] Triggering native Start Menu (Win key)")
        if not IS_WINDOWS:
            return {"success": False, "status": "unsupported", "message": "Start Menu requires Windows."}
        try:
            get_desktop_input().press("win")
        except Exception as exc:
            return {"success": False, "status": "error", "message": str(exc)}
        return {"success": True, "status": "success", "message": "Opening Start Menu", "output": "WIN_KEY"}

    logger.info("Opening %s via system executor", target_lower)

    # Request Chrome specifically. Opening the default browser can actually
    # launch Edge while falsely claiming Chrome succeeded.
    if target_lower == "chrome":
        try:
            import webbrowser
            if webbrowser.get("chrome").open("about:blank"):
                return {"success": True, "status": "success",
                        "message": "Chrome launch request accepted; window not independently verified.",
                        "output": "Chrome launch request"}
        except Exception as exc:
            logger.debug("Chrome browser controller unavailable: %s", exc)
        # Continue through the Start Menu scanner / OS fallback.

    # Special Case: Native Store Apps / URIs
    uri_map = {
        "whatsapp": "whatsapp:",
        "instagram": "instagram:",
        "spotify": "spotify:",
        "netflix": "netflix:",
        "messenger": "ms-messenger:"
    }
    
    if target_lower in uri_map:
        requested_uri = uri_map[target_lower]
        logger.info(f"Target found in URI map: {target_lower} -> {requested_uri}")
        try:
            _native_open(requested_uri)
            return {"success": True, "status": "success",
                    "message": f"OS accepted launch request for {target_lower}; window not verified.",
                    "output": requested_uri}
        except Exception as e:
            logger.warning(f"URI launch failed for {requested_uri}, falling back to shortcut scan: {e}")

    # Universal Windows App Scanner (Windows-only)
    try:
        if not IS_WINDOWS:
            raise FileNotFoundError("Start Menu scan is Windows-only")
        common_start = Path(os.environ.get('ALLUSERSPROFILE', 'C:\\ProgramData')) / 'Microsoft\\Windows\\Start Menu\\Programs'
        user_start = Path(os.environ.get('APPDATA', '')) / 'Microsoft\\Windows\\Start Menu\\Programs'
        app_paths = {}
        
        for start_dir in [common_start, user_start]:
            if start_dir.exists():
                for p in start_dir.rglob("*.lnk"):
                    name = p.stem.lower()
                    if "uninstall" not in name and "remove" not in name and "setup" not in name:
                        app_paths[name] = str(p)
                    
        # Find exact matches or substring matches
        matches = difflib.get_close_matches(target_lower, app_paths.keys(), n=1, cutoff=0.75)
        
        if not matches:
            for app_name in app_paths.keys():
                if target_lower == app_name or target_lower in app_name.split():
                    matches.append(app_name)
                    break 

        if matches:
            best_match = matches[0]
            app_path = app_paths[best_match]
            logger.info("Found App Match: %s -> %s", best_match, app_path)
            os.startfile(app_path)
            return {"success": True, "status": "success",
                    "app_used": best_match, "message": f"Start Menu launch requested for {best_match}; window not verified.",
                    "output": app_path}
        
    except Exception as e:
        logger.error("Failed scanning installed apps: %s", e)

    # Generic fallback: hand target to the OS default handler (no shell).
    try:
        _native_open(target)
        return {"success": True, "status": "success",
                "app_used": None, "message": f"OS launch requested for {target}; window not verified.",
                "output": target}
    except Exception as exc:
        return {"success": False, "status": "error", "message": str(exc)}

try:
    import ctypes
except Exception:  # noqa: BLE001
    ctypes = None

def media_control(action: str) -> Dict:
    # Virtual-Key Codes for media
    vk_media = {
        "play": 0xB3, "pause": 0xB3, "play_pause": 0xB3,
        "next": 0xB0, "previous": 0xB1, "stop": 0xB2,
        "mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF
    }
    action_key = action.lower()
    if action_key not in vk_media:
        return {"success": False, "status": "error", "message": f"Unknown media action: {action}"}
    if not IS_WINDOWS or ctypes is None:
        return {"success": False, "status": "unsupported", "message": "Media control is only supported on Windows."}
    vk_code = vk_media[action_key]
    ctypes.windll.user32.keybd_event(vk_code, 0, 0, 0)
    ctypes.windll.user32.keybd_event(vk_code, 0, 2, 0)
    return {"success": True, "status": "success", "message": f"Media action executing: {action}", "output": f"Sent VK {vk_code}"}

def power_state(action: str) -> Dict:
    action_key = action.lower()
    if not IS_WINDOWS or ctypes is None:
        return {"success": False, "status": "unsupported", "message": "Power control is only supported on Windows."}
    try:
        if action_key == "lock":
            locked = bool(ctypes.windll.user32.LockWorkStation())
            if not locked:
                return {"success": False, "status": "error",
                        "message": "Windows rejected the workstation lock request."}
            return {"success": True, "status": "success",
                    "message": "Windows accepted the lock request; screen state not verified."}
        elif action_key == "sleep":
            # Argument list (no shell) => no command injection.
            response = subprocess.run(
                ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
                capture_output=True, text=True, timeout=15,
            )
            if response.returncode != 0:
                return {"success": False, "status": "error",
                        "message": "Windows did not accept the sleep request."}
            return {"success": True, "status": "success",
                    "message": "Windows accepted a sleep request; actual sleep state not verified."}
        return {"success": False, "status": "error", "message": f"Unknown power action: {action}"}
    except Exception as exc:
        return {"success": False, "status": "error", "message": str(exc)}


def capture_screen(target: str = "") -> Dict:
    """Ask once before reading all monitors, including for direct tool calls."""
    from brain.screen_observation import capture_desktop, save_screen_image
    from core.action_policy import check_action
    from core.command_control import command_cancelled, cancelled_result

    denied = check_action("capture_screen", "Save all monitors as a local PNG under assets/memory")
    if denied is not None:
        return denied
    try:
        with capture_desktop(max_width=None) as image:
            if command_cancelled():
                return cancelled_result()
            filepath = save_screen_image(image)
            if filepath is None:
                return cancelled_result()
        return {"success": True, "status": "success", "message": f"Screen captured to {filepath}",
                "output": str(filepath)}
    except Exception as exc:
        logger.error("[SYSTEM] Screen capture failed (%s)", type(exc).__name__)
        return {"success": False, "status": "error", "message": "Could not capture and save the current screen."}


def run_system_check(target: str = "") -> Dict:
    """Trigger the Sentinel Protocol (Master Diagnostic)."""
    try:
        # Run via the current interpreter as an argument list (no shell).
        repo_root = Path(__file__).resolve().parents[1]
        res = subprocess.check_output(
            [sys.executable, "-m", "diagnostics.jarvis_master_check"],
            cwd=str(repo_root),
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
        )
        return {
            "success": True,
            "status": "diagnostic_report_generated",
            "message": (
                "Non-invasive diagnostic report generated; live Windows hardware, "
                "AI providers and end-to-end actions were NOT tested."
            ),
            "output": res,
        }
    except Exception as exc:
        return {"success": False, "status": "error", "message": f"Diagnostic tool failed: {str(exc)}"}

def quick_search(query: str) -> Dict:
    """Retrieve attributable DuckDuckGo snippets, not verified factual answers.

    The external service may return wrong or misleading content. Without real
    HTTPS source URLs, no successful search is reported.
    """
    from urllib.parse import urlsplit
    import ipaddress

    if not isinstance(query, str) or not query.strip() or len(query) > 300:
        return {
            "success": False,
            "status": "invalid_query",
            "message": "Search query must contain 1–300 characters.",
        }
    query = query.strip()
    try:
        from duckduckgo_search import DDGS
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=3))
    except Exception as exc:
        logger.warning("[SEARCH] External search failed (%s)", type(exc).__name__)
        return {
            "success": False,
            "status": "search_unavailable",
            "message": "Search provider was unavailable; no sources were retrieved.",
        }

    sources = []
    seen_urls = set()
    for result in results[:3]:
        if not isinstance(result, dict):
            continue
        title = result.get("title")
        url = result.get("href") or result.get("url")
        summary = result.get("body")
        if not all(isinstance(value, str) for value in (title, url, summary)):
            continue
        try:
            parts = urlsplit(url)
            if (
                parts.scheme != "https" or not parts.hostname
                or parts.username or parts.password
                or parts.hostname in {"localhost", "127.0.0.1", "::1"}
            ):
                continue
        except ValueError:
            continue
        if len(url) > 2048:
            continue
        try:
            address = ipaddress.ip_address(parts.hostname)
            if not address.is_global:
                continue
        except ValueError:
            pass  # A hostname, not a literal IP address.
        if url in seen_urls:
            continue
        seen_urls.add(url)
        sources.append({
            "title": " ".join(title.split())[:180],
            "url": url,
            "snippet": " ".join(summary.split())[:400],
        })

    if not sources:
        return {
            "success": False,
            "status": "no_attributable_results",
            "message": (
                "No search snippets with attributable HTTPS source links were retrieved. "
                "Jarvis cannot claim to have found an answer."
            ),
            "source_count": 0,
        }

    body = "\n\n".join(
        f"[{index}] {item['title']}\nURL: {item['url']}\n"
        f"Unverified search snippet: {item['snippet']}"
        for index, item in enumerate(sources, start=1)
    )
    return {
        "success": True,
        "status": "sources_retrieved",
        "message": (
            f"Retrieved {len(sources)} attributable search snippets. "
            "The underlying pages and facts have NOT been verified."
        ),
        "output": body,
        "source_count": len(sources),
        "sources": sources,
    }
