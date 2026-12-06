"""Render plain text with the host's offline speech synthesizer."""
import asyncio
import os
from pathlib import Path
import shutil
import subprocess
import sys


# Static program. The utterance is read as data from the private working
# directory, never interpolated into PowerShell, an argument or a filter.
_WINDOWS_SPEECH = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $dir = [Environment]::CurrentDirectory
    $voice.SetOutputToWaveFile([IO.Path]::Combine($dir, 'speech.wav'))
    $voice.Speak([IO.File]::ReadAllText([IO.Path]::Combine($dir, 'speech.txt')))
} finally {
    $voice.Dispose()
}
"""


async def synthesize_local(text: str, folder: Path) -> str:
    """Create speech.wav in a caller-owned temporary directory."""
    if sys.platform == "win32":
        system_root = Path(os.environ["SystemRoot"])
        program = system_root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        command = [str(program), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_SPEECH]
        options = {"creationflags": subprocess.CREATE_NO_WINDOW}
    else:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise FileNotFoundError("Offline speech requires FFmpeg with Flite on this platform.")
        command = [ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                   "flite=textfile=speech.txt:voice=slt", "-c:a", "pcm_s16le", "-y", "speech.wav"]
        options = {}
    (folder / "speech.txt").write_text(text, encoding="utf-8")
    proc = await asyncio.create_subprocess_exec(
        *command, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, **options,
    )
    try:
        status = await proc.wait()
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
    wav = folder / "speech.wav"
    if status or not wav.is_file() or wav.stat().st_size <= 44:
        raise OSError("Local speech synthesis did not produce audio.")
    return str(wav)
