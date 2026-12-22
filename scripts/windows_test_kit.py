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
TOOLS = ("windows_test_kit", "mic_check", "evaluate_microphone", "evaluate_microphone_stability", "diagnose_voice")


def sources(root):
    """Copy application modules only. Exclude personal settings, databases and logs."""
    yield Path("config.py")
    yield Path("main.py")
    yield Path("ui/styles.qss")
    yield Path("third_party/openjarvis/LICENSE")
    yield Path("third_party/openjarvis/README.md")
    yield Path("diagnostics/evidence.py")
    yield Path("diagnostics/jarvis_master_check.py")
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
               JARVIS_MODEL_MODE="local", JARVIS_LOCAL_PLANNER_TIMEOUT="12",
               WAKE_MODEL_NAME="", VOICE_MODEL_PATH=str(app / "voice" / "model"), PYGAME_HIDE_SUPPORT_PROMPT="1",
               N8N_WEBHOOK_URL="", JARVIS_ALLOW_CLOUD_STT="0", JARVIS_ALLOW_CLOUD_TTS="0",
               JARVIS_LOG_COMMAND_TEXT="0")
    for key in ("JARVIS_BLOCK_SKILLS", "JARVIS_BLOCK_SKILL_CAPABILITIES"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def run(app, *args, source=None):
    return subprocess.run([sys.executable, "-s", "-X", "utf8", *args],
                          cwd=source or app, env=safe_env(app), check=False).returncode


def confirm(question):
    """Require a whole affirmative answer. No implicit permission from a blank line."""
    while True:
        answer = input(f"{question} Type yes or no (Enter cancels) > ").strip().casefold()
        if answer in {"y", "yes"}:
            return True
        if answer in {"n", "no"}:
            return False
        if not answer:
            return None
        print("Unrecognized reply. Nothing has started. Please type yes or no.")


def launch_dashboard(app, results, *, source=None):
    print("The full assistant uses your microphone, stores local history and can run desktop actions.")
    if not confirm("Launch JARVIS?"):
        print("Launch cancelled. The dashboard did not start.")
        return 0
    print("Starting JARVIS. Keep this window open while the dashboard is running.", flush=True)
    env = safe_env(app)
    if sys.platform == "win32":
        # An inherited offscreen or minimal Qt platform can hide a real Windows UI.
        env["QT_QPA_PLATFORM"] = "windows"
        env.pop("QT_PLUGIN_PATH", None)
        env.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
    status = {"os": platform.system(), "python": platform.python_version(),
              "stage": "starting", "issue": None}
    signals = {
        "Initializing Qt application...": "qt_initializing",
        "QApplication created.": "qt_ready",
        "Main window displayed.": "window_shown",
        "Entering UI loop...": "event_loop",
    }
    issues = {
        "port 9999 is in use": "port_busy",
        "No module named": "missing_module",
        "DLL load failed": "dll_load_error",
        "Qt platform plugin": "qt_plugin_error",
        "UI launch failed": "ui_error",
        "Cannot start Jarvis": "import_error",
        "Jarvis failed": "startup_error",
    }
    try:
        with subprocess.Popen(
            [sys.executable, "-s", "-X", "utf8", "-X", "faulthandler", "-u", str((source or app).resolve() / "main.py")],
            cwd=app, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
        ) as child:
            for line in child.stdout:
                print(line, end="", flush=True)
                # Only retain known startup markers, never console lines or transcripts.
                if status["stage"] == "event_loop":
                    continue
                for phrase, stage in signals.items():
                    if phrase in line:
                        status["stage"] = stage
                for phrase, issue in issues.items():
                    if phrase in line and not status["issue"]:
                        status["issue"] = issue
            code = child.wait()
    except OSError as exc:
        code = 1
        status.update(issue="launch_error", errno=exc.errno)
    if not code and status["stage"] == "event_loop":
        print("Dashboard closed normally.")
        return 0
    status["exit_code"] = code
    if not status["issue"]:
        status["issue"] = "unexpected_exit" if code else "startup_unconfirmed"
    if status["issue"] == "port_busy":
        print("Check whether JARVIS is already open. Only one copy can use port 9999.")
    print("Diagnostic summary", status)
    try:
        results.mkdir(exist_ok=True, parents=True)
        path = results / f"startup-{datetime.now():%Y%m%d-%H%M%S-%f}.json"
        with path.open("x", encoding="utf-8") as stream:
            json.dump(status, stream, indent=2)
        print("Startup report", path)
    except OSError:
        print("Could not save the report. The diagnostic summary is shown above.")
    return 1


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


def check_mic(app, report, rounds, *, signal=False):
    args = ["--rounds", str(rounds)] if rounds else ["--check-only"]
    if signal:
        args = ["--signal"]
    code = run(app, "-m", "scripts.evaluate_microphone", "--choose-input", *args, str(report),
               source=Path(__file__).resolve().parents[1])
    if not report.is_file() or not report.stat().st_size:
        print("The listener could not start. Check the error above.")
        return
    result = json.loads(report.read_text(encoding="utf-8"))
    if result["status"] in ("declined", "interrupted"):
        print("Microphone test cancelled. Start again to complete the test.")
    elif result["status"] == "measured":
        counts = result["totals"]
        print(f'Exact trials {counts["exact"]}/{counts["trials"]}. '
              f'Queue drops {result["queue_drops"]}. Input overflows {result["input_overflow_events"]}.')
    elif result["status"] == "input_supported":
        print("Input supports 16 kHz mono. Choose 8 to check levels before testing speech.")
    elif result["status"].startswith("signal_"):
        print(f'Peak {result["peak_percent"]}% | frames {result["frames"]} | '
              f'queue drops {result["queue_drops"]} | overflows {result["input_overflow_events"]}')
        print({
            "signal_silent": "No signal. Unmute the microphone or try a different input.",
            "signal_low": "Very low level. Speak closer or raise the Windows input volume.",
            "signal_clipping": "Input is clipping. Reduce the Windows input volume.",
            "signal_incomplete": "Unexpected audio frame count or dropped audio. Close other audio apps or try the WASAPI input.",
            "signal_detected": "Audio detected. Try option 2 on the same input to check speech recognition.",
        }[result["status"]])
    elif result["status"] in ("stream_unavailable", "input_unavailable", "stream_lost", "backend_unavailable"):
        print("Check Windows microphone privacy, the selected input and other apps using the microphone.")
    print("Report", report, "(exit code", str(code) + ")")


def menu(app, results):
    results.mkdir(exist_ok=True)
    print("Close JARVIS first. The tests never dispatch commands or save recordings.")
    while True:
        print("\n1  Check microphone format (no capture)\n2  Quick test, 6 phrases\n"
              "3  Quiet room, 30 phrases\n4  Background noise, 30 phrases\n"
              "5  Play local speaker test\n6  Open results folder\n7  30-minute idle microphone stability test\n8  Check input levels for 5 seconds\n0  Exit")
        choice = input("Select a number > ").strip()
        if choice == "0":
            return
        if choice == "6":
            os.startfile(str(results))
            continue
        if choice == "7":
            report = results / f"stability-{datetime.now():%Y%m%d-%H%M%S-%f}.json"
            run(app, "-m", "scripts.evaluate_microphone_stability", "--choose-input", str(report),
                source=Path(__file__).resolve().parents[1])
            continue
        labels = {"1": "device", "2": "quick", "3": "quiet", "4": "noise", "5": "speaker", "8": "signal"}
        if choice not in labels:
            continue
        report = results / f"{labels[choice]}-{datetime.now():%Y%m%d-%H%M%S-%f}.json"
        if choice == "5":
            code = run(app, "-m", "scripts.diagnose_voice", source=Path(__file__).resolve().parents[1])
            heard = confirm("Did you hear the full sentence clearly?")
            with report.open("x", encoding="utf-8") as stream:
                json.dump({"os": platform.system(), "release": platform.release(),
                           "playback_exit": code, "user_confirmed_audible": heard}, stream, indent=2)
            print("Report", report)
        else:
            check_mic(app, report, {"1": 0, "2": 1, "3": 5, "4": 5, "8": 0}[choice], signal=choice == "8")


def main():
    if sys.platform != "win32":
        raise SystemExit("Run this launcher on Windows x64.")
    mode = sys.argv[1]
    if mode == "install":
        install()
        return
    app = Path(__file__).resolve().parents[1]
    if mode in {"installed", "installed-tests"}:
        base = Path(sys.prefix).resolve().parent
        expected = (Path(os.environ["LOCALAPPDATA"]) / "JarvisTest").resolve()
        if sys.prefix == sys.base_prefix or base.parent != expected:
            raise SystemExit("Unable to verify the JARVIS installation folder.")
        if not (app / "main.py").is_file() or not (app / "ui/styles.qss").is_file():
            raise SystemExit("Extract the entire JARVIS update folder before starting.")
        if mode == "installed-tests":
            menu(base / "app", Path(sys.argv[2]))
            return
        # Use updated code and assets with the existing local model and working data.
        raise SystemExit(launch_dashboard(base / "app", Path(sys.argv[2]), source=app))
    if mode == "app":
        raise SystemExit(launch_dashboard(app, Path(sys.argv[2])))
    elif mode == "test":
        menu(app, Path(sys.argv[2]))


if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("Closed by user.")
