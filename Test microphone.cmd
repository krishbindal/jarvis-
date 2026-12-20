@echo off
setlocal EnableExtensions DisableDelayedExpansion
if not exist "%~dp0Start JARVIS.cmd" (
    echo Extract the entire ZIP and keep the launchers together.
    pause
    exit /b 1
)
set "JARVIS_KIT_TEST=1"
"%~dp0Start JARVIS.cmd"
