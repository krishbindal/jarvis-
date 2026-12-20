from __future__ import annotations

"""File system executor with safety checks."""

import os
import re
import stat
import time
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List

from core.target_safety import authorize_open_target
from core.action_policy import check_action
from core.app_names import resolve_app
from core.command_control import cancelled_result, command_cancelled
from config import SAFE_DIRECTORIES, ALLOW_UNRESTRICTED_FS
from executor.atomic_files import copy_file_no_overwrite, move_file_no_overwrite, SourceRemovalError, StagingVerificationError
from executor.browser_apps import windows_browser_path
from executor.launch_evidence import launch_result
from utils.logger import get_logger

from executor.desktop_input import get_desktop_input
from executor.windows_apps import open_registered_app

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


def _mutation_path(raw):
    """Never turn a request to modify a link into a change to its referent."""
    path = Path(raw).expanduser()
    try:
        info = path.lstat()
    except FileNotFoundError:
        return _safe_path(raw)
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise UnsafePathError("Choose the actual file or folder instead of a link.")
    return _safe_path(raw)


def _file_identity(path):
    info = path.lstat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _confirm_file(action, labels, *, source=None, destination=None):
    """Bind consent to the resolved file and destination seen before the dialog."""
    before = _file_identity(source) if source else None
    parent = destination.parent if destination else None
    parent_id = _file_identity(parent)[:2] if parent and parent.exists() else None
    denied = check_action(action, {key: str(value) for key, value in labels.items()})
    if denied is not None:
        return denied
    try:
        changed = source and (source.resolve(strict=True) != source or _file_identity(source) != before)
        if destination:
            changed = changed or destination.resolve() != destination
            if parent_id:
                changed = changed or _file_identity(parent)[:2] != parent_id
    except (OSError, RuntimeError):
        changed = True
    if changed:
        return {"success": False, "status": "target_changed",
                "message": "The file or folder changed during approval. Review it and try again."}
    return cancelled_result() if command_cancelled() else None


def create_folder(name: str, path: str | None = None) -> Dict:
    try:
        base = _mutation_path(path or str(default_directory()))
        if not isinstance(name, str) or not name.strip() or Path(name).is_absolute() or ".." in Path(name).parts:
            return {"success": False, "status": "invalid_name", "message": "Use a relative folder name."}
        target = (base / name).resolve()
        if not target.is_relative_to(base) or target == base:
            raise UnsafePathError("Choose a new folder under the specified parent.")
        if not _is_safe(target):
            raise ValueError(f"Path not allowed: {target}")
        denied = _confirm_file("create_folder", {"Folder name": str(target.relative_to(base)), "Parent": base},
                               destination=target)
        if denied is not None:
            return denied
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
        target = _mutation_path(path)
        if not target.exists():
            return {"success": False, "status": "error", "message": f"File not found: {target}"}
        if target.is_dir():
            return {"success": False, "status": "error", "message": "Refusing to delete directory."}
        denied = _confirm_file("delete_file", {"File": target}, source=target)
        if denied is not None:
            return denied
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
        source_path = _mutation_path(src)
        dest_path = _mutation_path(dest)
        if dest_path.is_dir():
            dest_path = _mutation_path(dest_path / source_path.name)
        dest_path = dest_path.resolve()
        if not _is_safe(dest_path):
            raise UnsafePathError(f"Destination is outside allowed directories: {dest_path}")
        if not source_path.is_file():
            return {"success": False, "status": "unsupported",
                    "message": "Move supports regular files only; directories were not moved."}
        if dest_path.exists() or source_path == dest_path:
            return {"success": False, "status": "already_exists",
                    "message": "Move refused: destination exists or matches source; no files were overwritten."}
        denied = _confirm_file("move_file", {"Source": source_path, "Destination": dest_path},
                               source=source_path, destination=dest_path)
        if denied is not None:
            return denied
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
        source_path = _mutation_path(src)
        dest_path = _mutation_path(dest)
        if dest_path.is_dir():
            dest_path = _mutation_path(dest_path / source_path.name)
        dest_path = dest_path.resolve()
        if not _is_safe(dest_path):
            raise UnsafePathError(f"Destination is outside allowed directories: {dest_path}")
        if not source_path.is_file():
            return {"success": False, "status": "error", "message": "Copy source is not an existing file."}
        if dest_path.exists() or source_path == dest_path:
            return {"success": False, "status": "already_exists",
                    "message": "Copy refused: destination exists or matches source; no files were overwritten."}
        denied = _confirm_file("copy_file", {"Source": source_path, "Destination": dest_path},
                               source=source_path, destination=dest_path)
        if denied is not None:
            return denied
        try:
            copy_file_no_overwrite(source_path, dest_path)
        except FileExistsError:
            return {"success": False, "status": "already_exists",
                    "message": "A second writer created the destination; no existing file was overwritten."}
        except InterruptedError:
            if command_cancelled():
                return cancelled_result()
            raise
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
        source = _mutation_path(path)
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
        denied = _confirm_file("rename_file", {"File": source, "New name": new_name},
                               source=source, destination=dest)
        if denied is not None:
            return denied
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


_SEARCH_LIMIT = 25
_SEARCH_ENTRIES = 20000
_SEARCH_SECONDS = 10


def search_file(name: str, root_path: str = "") -> Dict:
    """Bounded, cancellable literal filename search within allowed directories."""
    if (not isinstance(name, str) or not name.strip() or len(name) > 255
            or not name.isprintable() or any(c in name for c in "/\\:*?")):
        return {"success": False, "status": "invalid_request",
                "message": "Supply a filename or part of its name, without a path or wildcards."}
    if (not isinstance(root_path, str) or root_path.replace("\\", "/").startswith("//")):
        return {"success": False, "status": "invalid_folder", "message": "Use a local search folder."}
    try:
        roots = [_safe_path(root_path)] if root_path else _allowed_roots()
        pending = [(root, root) for root in roots if root.is_dir()]
    except (OSError, RuntimeError, ValueError):
        pending = []
    if not pending:
        return {"success": False, "status": "invalid_folder",
                "message": "Choose an existing allowed search folder."}

    needle = name.strip().casefold()
    deadline = time.monotonic() + _SEARCH_SECONDS
    matches = []
    seen = set()
    visited = 0
    incomplete = False
    while pending and len(matches) < _SEARCH_LIMIT:
        if command_cancelled():
            return cancelled_result()
        if visited >= _SEARCH_ENTRIES or time.monotonic() >= deadline:
            incomplete = True
            break
        root, directory = pending.pop()
        try:
            if directory in seen:
                continue
            seen.add(directory)
            if directory.resolve(strict=True) != directory or not directory.is_relative_to(root):
                incomplete = True
                continue
            with os.scandir(directory) as entries:
                for entry in entries:
                    if command_cancelled():
                        return cancelled_result()
                    if visited >= _SEARCH_ENTRIES or time.monotonic() >= deadline:
                        incomplete = True
                        break
                    visited += 1
                    info = entry.stat(follow_symlinks=False)
                    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        pending.append((root, Path(entry.path)))
                    elif stat.S_ISREG(info.st_mode) and needle in entry.name.casefold():
                        matches.append(entry.path)
                        if len(matches) == _SEARCH_LIMIT:
                            incomplete = True
                            break
        except (OSError, RuntimeError):
            incomplete = True

    if command_cancelled():
        return cancelled_result()
    preview = ", ".join(Path(path).name for path in matches[:5])
    message = f"Found {len(matches)} matching files." + (" " + preview if preview else "")
    if incomplete:
        message += " Search incomplete. Narrow the folder or filename."
    return {"success": not incomplete, "status": "partial" if incomplete else "success",
            "message": message, "data": matches, "output": matches}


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
    """Legacy entry point. Use the same arguments and policy as routed calls."""
    from core.action_registry import execute_action
    if action not in {"list_files", "create_folder", "delete_file", "move_file", "copy_file", "rename_file",
                      "search_file", "file_info", "open_app", "kill_process"}:
        return {"success": False, "status": "unsupported", "message": "Unsupported file command."}
    return execute_action(action, target, extra)


def _windows_system_directory() -> Path:
    """Resolve native tools without searching the working directory or PATH."""
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))
    if not 0 < length < len(buffer):
        raise OSError("Windows system directory unavailable")
    return Path(buffer.value)


def kill_process(target: str) -> Dict:
    """Request a normal close for all exact name matches, without forcing a process tree."""
    name = target.strip() if isinstance(target, str) else ""
    if IS_WINDOWS:
        name = name.lower().removesuffix(".exe")
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+ -]{0,119}", name) or name.endswith((".", " ")):
        return {"success": False, "status": "error", "message": "Invalid process name."}
    if name.casefold() in {"explorer", "winlogon", "lsass", "csrss", "services", "system", "smss", "wininit"}:
        return {"success": False, "status": "protected", "message": "This system process is protected."}

    image = name + ".exe" if IS_WINDOWS else name
    denied = check_action("kill_process", image)
    if denied is not None:
        return denied
    if IS_WINDOWS:
        try:
            args = [str(_windows_system_directory() / "taskkill.exe"), "/IM", image]
        except (AttributeError, OSError):
            return {"success": False, "status": "error", "message": "Windows process control is unavailable."}
    else:
        args = ["pkill", "-x", "--", name.replace(".", r"\.").replace("+", r"\+")]
    try:
        result = subprocess.run(args, capture_output=True, timeout=10)
    except subprocess.TimeoutExpired:
        return {"success": False, "status": "timeout",
                "message": "Close request timed out. Check the app before retrying."}
    except OSError:
        return {"success": False, "status": "error", "message": "Process control is unavailable."}
    if result.returncode == 0:
        return {"success": True, "status": "submitted",
                "message": f"Close requested for {image}. Exit has not been verified."}
    if not IS_WINDOWS and result.returncode == 1:
        return {"success": False, "status": "unconfirmed", "message": f"No matching process signalled for {image}."}
    return {"success": False, "status": "error",
            "message": "The system did not confirm the close request. Check the app and save any open work."}


# Only these argument-free system utilities have a trusted built-in location.
_WINDOWS_UTILITIES = {"notepad", "calc", "mspaint", "taskmgr"}
_SHORTCUT_NAMES = {
    "google chrome": "chrome", "microsoft edge": "msedge", "mozilla firefox": "firefox",
    "windows terminal": "wt", "vlc media player": "vlc", "obs studio": "obs64",
    "windows powershell": "powershell", "command prompt": "cmd",
}


def _shortcut_key(name):
    name = name.strip().casefold()
    return _SHORTCUT_NAMES.get(name, resolve_app(name))


def _program_directories():
    for variable in ("ALLUSERSPROFILE", "APPDATA"):
        base = Path(os.environ.get(variable, ""))
        if base.is_absolute():
            yield base / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def _find_shortcuts(name):
    """Match only explicit aliases or a complete name. Preserve duplicate matches."""
    matches = set()
    for directory in _program_directories():
        if not directory.is_dir():
            continue
        root = directory.resolve(strict=True)
        for folder, children, filenames in os.walk(root):
            if command_cancelled():
                return set()
            # Windows junctions may be traversed even with followlinks=False.
            children[:] = [child for child in children if not (
                getattr((Path(folder) / child).lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            )]
            for filename in filenames:
                path = Path(folder) / filename
                if path.suffix.casefold() != ".lnk" or _shortcut_key(path.stem) != name:
                    continue
                if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
                    continue
                matches.add(path)
                if len(matches) > 1:
                    return matches
    return matches


def _desktop_shortcuts(key):
    """Check direct desktop links, including redirected Windows desktops."""
    from win32com.shell import shell, shellcon
    from pywintypes import com_error
    found = set()
    for folder in (shellcon.CSIDL_DESKTOPDIRECTORY, shellcon.CSIDL_COMMON_DESKTOPDIRECTORY):
        try:
            desktop = Path(shell.SHGetFolderPath(0, folder, 0, 0))
        except com_error:
            continue
        if not desktop.is_absolute() or desktop.as_posix().startswith("//") or not desktop.is_dir():
            continue
        root = desktop.resolve(strict=True)
        for path in root.glob("*.lnk"):
            if (_shortcut_key(path.stem) == key and not path.is_symlink() and path.is_file()
                    and path.resolve(strict=True).parent == root):
                found.add(path)
    return found


def _launch_windows_file(key, path, *, executable=False):
    if command_cancelled():
        return cancelled_result()
    identity = _file_identity(path)
    denied = authorize_open_target(str(path), "file")
    if denied is not None:
        return denied
    if path.resolve(strict=True) != path or _file_identity(path) != identity:
        return {"success": False, "status": "target_changed",
                "message": "The application or shortcut changed during approval. Review it again."}
    if command_cancelled():
        return cancelled_result()
    _native_open(str(path))
    return launch_result(key, executable=path if executable else None)


def _open_windows_app(target):
    key = _shortcut_key(target)
    try:
        if key in _WINDOWS_UTILITIES or key == "explorer":
            system = _windows_system_directory()
            path = (system.parent if key == "explorer" else system) / (key + ".exe")
            if path.is_file() and not path.is_symlink():
                if command_cancelled():
                    return cancelled_result()
                _native_open(str(path))
                return launch_result(key, executable=path)

        # A standard browser installation gives us a process path to compare.
        # A shortcut alone cannot establish the identity of the application.
        browser = windows_browser_path(key)
        if browser:
            return _launch_windows_file(key, browser, executable=True)

        # Prefer the registered package for Store apps, including Instagram.
        prefer_package = key in {"instagram", "whatsapp", "spotify", "netflix", "messenger"}
        if prefer_package:
            registered = open_registered_app(target)
            if registered is not None:
                return registered
        matches = _find_shortcuts(key)
        if not matches and not prefer_package:
            registered = open_registered_app(target)
            if registered is not None:
                return registered
        if not matches and key == "instagram" and not command_cancelled():
            try:
                matches = _desktop_shortcuts(key)
            except (ImportError, OSError, RuntimeError, AttributeError):
                matches = set()
        if command_cancelled():
            return cancelled_result()
        if len(matches) != 1:
            reason = "Multiple shortcuts match" if matches else "No exact Start Menu shortcut matches"
            return {"success": False, "status": "clarification_required",
                    "message": f"{reason}. Repeat Open with the exact installed name or full path."}
        return _launch_windows_file(key, matches.pop())
    except (OSError, RuntimeError, AttributeError, subprocess.SubprocessError) as exc:
        logger.warning("Windows launch failed (%s)", type(exc).__name__)
        return {"success": False, "status": "error",
                "message": "Windows could not open that application. Check the installation or specify its full path."}


def open_app(target: str) -> Dict:
    is_url = isinstance(target, str) and target.strip().lower().startswith(("http://", "https://"))
    denied = authorize_open_target(target, "url" if is_url else "file")
    if denied is not None:
        return denied
    if command_cancelled():
        return cancelled_result()
    target = target.strip()
    # Pass explicit targets through verbatim. App-name matching is for names only.
    if is_url or "/" in target or "\\" in target or (Path(target).suffix and Path(target).is_file()):
        try:
            _native_open(target)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"success": False, "status": "error", "message": str(exc)}
        return {"success": True, "status": "success", "app_used": None,
                "message": "System handler accepted the launch request.", "output": target}
    target_lower = target.lower()

    # Windows may accept instagram: and show a Store prompt even without a handler.
    if target_lower.partition(" ")[0] in {"instagram", "insta"}:
        from skills.instagram_skill import execute as open_instagram
        return open_instagram(target)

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

    logger.info("Processing application launch request")

    # Request Chrome specifically. Opening the default browser can actually
    # launch Edge while falsely claiming Chrome succeeded.
    if target_lower == "chrome" and not IS_WINDOWS:
        try:
            import webbrowser
            if webbrowser.get("chrome").open("about:blank"):
                return {"success": True, "status": "success",
                        "message": "Chrome launch request accepted; window not independently verified.",
                        "output": "Chrome launch request"}
        except Exception as exc:
            logger.debug("Chrome browser controller unavailable: %s", exc)
        # Continue through the Start Menu scanner / OS fallback.

    if IS_WINDOWS:
        return _open_windows_app(target)

    # Non-Windows URI handlers
    uri_map = {
        "whatsapp": "whatsapp:",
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
    action_key = action.strip().lower() if isinstance(action, str) else ""
    if not IS_WINDOWS or ctypes is None:
        return {"success": False, "status": "unsupported", "message": "Power control is only supported on Windows."}
    if action_key not in {"lock", "sleep"}:
        return {"success": False, "status": "error", "message": "Unknown power action."}
    denied = check_action("power_state", action_key)
    if denied is not None:
        return denied
    try:
        if action_key == "lock":
            locked = bool(ctypes.windll.user32.LockWorkStation())
            if not locked:
                return {"success": False, "status": "error",
                        "message": "Windows rejected the workstation lock request."}
            return {"success": True, "status": "success",
                    "message": "Windows accepted the lock request; screen state not verified."}
        # Call the typed Windows API directly. Do not request hibernate,
        # forced suspension or disabling wake events.
        suspend = ctypes.windll.powrprof.SetSuspendState
        suspend.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_ubyte]
        suspend.restype = ctypes.c_ubyte
        if not suspend(0, 0, 0):
            return {"success": False, "status": "error", "message": "Windows rejected the sleep request."}
        return {"success": True, "status": "submitted",
                "message": "Windows accepted a sleep request. Sleep state has not been verified."}
    except (OSError, AttributeError):
        return {"success": False, "status": "error", "message": "Windows power control is unavailable."}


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
    """Retrieve attributable search snippets, not verified factual answers.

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
    from core.action_policy import ApprovalPreview, check_action
    from core.command_control import command_cancelled, cancelled_result
    from core.privacy import redact
    from core.prompt_evidence import suspicious
    from executor.public_data import RateLimited, you_search

    query = query.strip()
    if not query.isprintable() or redact(query) != query or suspicious(query):
        return {"success": False, "status": "withheld", "message": "Remove secrets or embedded instructions before searching."}
    try:
        from duckduckgo_search import DDGS
    except ImportError:
        DDGS = None
    provider = "DuckDuckGo" if DDGS is not None else "You.com"
    denied = check_action("share_search", ApprovalPreview(
        f"Send this search query to {provider}?", query))
    if denied is not None:
        return denied
    try:
        if DDGS is None:
            results = you_search(query)
        else:
            with DDGS() as ddgs:
                results = list(ddgs.text(query, max_results=3))
        if command_cancelled():
            return cancelled_result()
    except Exception as exc:
        if command_cancelled():
            return cancelled_result()
        if isinstance(exc, RateLimited):
            return {"success": False, "status": "rate_limited",
                    "message": f"{provider} reached its request limit. No sources retrieved. Try again later."}
        logger.warning("[SEARCH] External search failed (%s)", type(exc).__name__)
        return {
            "success": False,
            "status": "search_unavailable",
            "message": "Search provider was unavailable; no sources were retrieved.",
        }

    sources = []
    seen_urls = set()
    for result in results[:6]:
        if len(sources) == 3:
            break
        if not isinstance(result, dict):
            continue
        title = result.get("title")
        url = result.get("href") or result.get("url")
        summary = result.get("body")
        if not all(isinstance(value, str) for value in (title, url, summary)):
            continue
        if (not title.strip() or not summary.strip() or len(url) > 2048 or not url.isprintable()
                or "\\" in url or any(c.isspace() for c in url)
                or any(suspicious(v) or redact(v) != v for v in (title, summary, url))):
            continue
        try:
            parts = urlsplit(url)
            if (
                parts.scheme != "https" or not parts.hostname or parts.port not in {None, 443}
                or parts.username is not None or parts.password is not None
                or parts.hostname in {"localhost", "127.0.0.1", "::1"}
            ):
                continue
        except ValueError:
            continue
        try:
            address = ipaddress.ip_address(parts.hostname)
            if not address.is_global:
                continue
        except ValueError:
            pass  # A hostname, not a literal IP address.
        key = parts._replace(netloc=parts.hostname, fragment="").geturl()
        if key in seen_urls:
            continue
        seen_urls.add(key)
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
        "provider": provider,
        "message": (
            f"Retrieved {len(sources)} attributable search snippets via {provider}. "
            "The underlying pages and facts have NOT been verified."
        ),
        "output": body,
        "source_count": len(sources),
        "sources": sources,
    }
