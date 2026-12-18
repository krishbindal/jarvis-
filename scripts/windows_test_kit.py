"""Install and run the local Windows hardware acceptance kit."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from urllib.request import urlopen
import zipfile

MODEL = "vosk-model-small-en-us-0.15"
MODEL_DIGEST = "30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498"
PACKAGES = ("automation", "brain", "core", "executor", "hardware", "memory",
            "skills", "triggers", "ui", "utils", "voice")
TOOLS = ("windows_test_kit", "evaluate_microphone", "evaluate_microphone_stability", "diagnose_voice")


def sources(root):
    """Copy application modules only. Exclude personal settings, databases and logs."""
    yield Path("config.py")
    yield Path("main.py")
    for name in PACKAGES:
        for path in sorted((root / name).rglob("*.py")):
            if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
                raise ValueError("Unexpected link in application sources")
            yield path.relative_to(root)
    for name in TOOLS:
        yield Path("scripts", name + ".py")


def install_model(source, app):
    archive = source / "vendor" / "model.zip"
    if not archive.exists():
        archive = app.parent / "model.zip"
        print("Downloading the small US English Vosk model...", flush=True)
        with urlopen(f"https://alphacephei.com/vosk/models/{MODEL}.zip", timeout=90) as response:
            with archive.open("xb") as output:
                shutil.copyfileobj(response, output)
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != MODEL_DIGEST:
            raise ValueError("Vosk checksum mismatch. Download a fresh copy of the kit.")
        stream.seek(0)
        with zipfile.ZipFile(stream) as verified:
            verified.extractall(app / "voice")
    (app / "voice" / MODEL).rename(app / "voice" / "model")


def safe_env(app):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
        ("JARVIS_", "PYTHON", "N8N_", "GROQ_", "GEMINI_", "EMAIL_", "SMTP_", "JH_"))}
    env.update(PYTHON_DOTENV_DISABLED="1", PYTHONNOUSERSITE="1", PYTHONUTF8="1",
               VOICE_MODEL_PATH=str(app / "voice" / "model"), PYGAME_HIDE_SUPPORT_PROMPT="1",
               N8N_WEBHOOK_URL="", JARVIS_ALLOW_CLOUD_STT="0", JARVIS_ALLOW_CLOUD_TTS="0",
               JARVIS_LOG_COMMAND_TEXT="0")
    return env


def run(app, *args):
    return subprocess.run([sys.executable, "-s", "-X", "utf8", *args],
                          cwd=app, env=safe_env(app), check=False).returncode


def desktop_folder():
    import ctypes
    path = ctypes.create_unicode_buffer(32768)
    # CSIDL_DESKTOPDIRECTORY also respects Windows Desktop redirection.
    result = ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, path)
    if result or not path.value:
        raise OSError("Windows could not locate the Desktop.")
    return Path(path.value)


def make_launchers(desktop, base):
    if not all(c in "0123456789-" for c in base.name):
        raise ValueError("Invalid kit identifier")
    for i in range(1, 1000):
        folder = desktop / ("JARVIS Hardware Test" + (f" ({i})" if i > 1 else ""))
        try:
            folder.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise FileExistsError("No unused test folder name available")
    (folder / "Results").mkdir()
    for filename, mode in (("Start tests", "test"), ("Open JARVIS", "app")):
        body = f"""@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "BASE=%LOCALAPPDATA%\\JarvisTest\\{base.name}"
"%BASE%\\env\\Scripts\\python.exe" -I -X utf8 "%BASE%\\app\\scripts\\windows_test_kit.py" {mode} "%~dp0Results"
if errorlevel 1 echo The operation did not finish successfully. See the message above.
pause
"""
        (folder / (filename + ".cmd")).write_text(body, encoding="ascii", newline="\r\n")
    (folder / "Read me.txt").write_text(
        "Start tests.cmd opens the guided checks. Close JARVIS before testing.\n"
        "Open JARVIS.cmd starts the real assistant with local speech. It can act on your PC.\n"
        "Use non-sensitive test phrases. Use TALK for activation. Wake models are separate.\n"
        "Only send JSON files from Results after reviewing them. No recording is saved by the tests.\n"
        "Windows Settings > Privacy & security > Microphone must allow desktop apps.\n"
        "Choose your default input and output in Settings > System > Sound.\n"
        "To uninstall this copy, close it and remove this Desktop folder and the following folder.\n"
        f"{base}\n", encoding="utf-8-sig")
    return folder


def install():
    source = Path(__file__).resolve().parents[1]
    base = Path(sys.prefix).parent
    expected = Path(os.environ["LOCALAPPDATA"]) / "JarvisTest" / os.environ["JH_ID"]
    if base.resolve() != expected.resolve() or sys.prefix == sys.base_prefix:
        raise RuntimeError("Start setup with Install Windows Test.cmd")
    app = base / "app"
    app.mkdir()
    for rel in sources(source):
        (app / rel).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(source / rel, app / rel)
    install_model(source, app)
    smoke = ("from PySide6.QtWidgets import QApplication; import sounddevice, pygame, vosk; "
             "from core.app import JarvisApp; vosk.Model('voice/model')")
    if run(app, "-c", smoke):
        raise RuntimeError("Application import or voice model check failed.")
    folder = make_launchers(desktop_folder(), base)
    print("Created", folder)
    os.startfile(str(folder))


def check_mic(app, report, rounds):
    args = ["--rounds", str(rounds)] if rounds else ["--check-only"]
    code = run(app, "-m", "scripts.evaluate_microphone", *args, str(report))
    if not report.is_file() or not report.stat().st_size:
        print("The listener could not start. Check the error above.")
        return
    result = json.loads(report.read_text(encoding="utf-8"))
    if result["status"] == "measured":
        counts = result["totals"]
        print(f'Exact trials {counts["exact"]}/{counts["trials"]}. '
              f'Queue drops {result["queue_drops"]}. Input overflows {result["input_overflow_events"]}.')
    elif result["status"] == "input_supported":
        print("Default input supports 16 kHz mono. Try the quick test next.")
    elif result["status"] in ("stream_unavailable", "input_unavailable", "stream_lost", "backend_unavailable"):
        print("Check Windows microphone privacy, the default input and other apps using the microphone.")
    print("Report", report, "(exit code", str(code) + ")")


def menu(app, results):
    results.mkdir(exist_ok=True)
    print("Close JARVIS first. The tests never dispatch commands or save recordings.")
    while True:
        print("\n1  Check default microphone (no capture)\n2  Quick test, 6 phrases\n"
              "3  Quiet room, 30 phrases\n4  Background noise, 30 phrases\n"
              "5  Play local speaker test\n6  Open results folder\n7  30-minute idle microphone stability test\n0  Exit")
        choice = input("Select a number > ").strip()
        if choice == "0":
            return
        if choice == "6":
            os.startfile(str(results))
            continue
        if choice == "7":
            report = results / f"stability-{datetime.now():%Y%m%d-%H%M%S-%f}.json"
            run(app, "-m", "scripts.evaluate_microphone_stability", str(report))
            continue
        labels = {"1": "device", "2": "quick", "3": "quiet", "4": "noise", "5": "speaker"}
        if choice not in labels:
            continue
        report = results / f"{labels[choice]}-{datetime.now():%Y%m%d-%H%M%S-%f}.json"
        if choice == "5":
            code = run(app, "-m", "scripts.diagnose_voice")
            heard = input("Did you hear the full sentence clearly? Type YES if so > ").strip() == "YES"
            with report.open("x", encoding="utf-8") as stream:
                json.dump({"os": platform.system(), "release": platform.release(),
                           "playback_exit": code, "user_confirmed_audible": heard}, stream, indent=2)
            print("Report", report)
        else:
            check_mic(app, report, {"1": 0, "2": 1, "3": 5, "4": 5}[choice])


def main():
    if sys.platform != "win32":
        raise SystemExit("Run this launcher on Windows x64.")
    mode = sys.argv[1]
    if mode == "install":
        install()
        return
    app = Path(__file__).resolve().parents[1]
    if mode == "app":
        print("The full assistant uses your microphone, stores local history and can run desktop actions.")
        if input("Type YES to launch > ").strip() == "YES":
            raise SystemExit(run(app, "main.py"))
    elif mode == "test":
        menu(app, Path(sys.argv[2]))


if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("Closed by user.")
