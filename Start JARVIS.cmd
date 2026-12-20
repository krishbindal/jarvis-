@echo off
setlocal EnableExtensions DisableDelayedExpansion
title JARVIS - Dashboard
set "JARVIS_FOUND="
if not exist "%~dp0scripts\windows_test_kit.py" goto extract
if not defined LOCALAPPDATA goto missing
for /d %%D in ("%LOCALAPPDATA%\JarvisTest\*-*-*") do (
    if exist "%%~fD\env\Scripts\python.exe" if exist "%%~fD\app\main.py" if exist "%%~fD\app\scripts\windows_test_kit.py" (
        if defined JARVIS_FOUND goto multiple
        set "JARVIS_FOUND=%%~fD"
    )
)
if not defined JARVIS_FOUND goto missing
:launch
set "JARVIS_MODE=installed"
if defined JARVIS_KIT_TEST set "JARVIS_MODE=installed-tests"
"%JARVIS_FOUND%\env\Scripts\python.exe" -I -X utf8 "%~dp0scripts\windows_test_kit.py" "%JARVIS_MODE%" "%~dp0Results"
if errorlevel 1 goto failed
goto finish
:multiple
echo Found multiple JARVIS installations. Check the ID in the Desktop folder's Read me.txt.
for /d %%D in ("%LOCALAPPDATA%\JarvisTest\*-*-*") do (
    if exist "%%~fD\env\Scripts\python.exe" if exist "%%~fD\app\main.py" if exist "%%~fD\app\scripts\windows_test_kit.py" (
        echo Installation "%%~nxD"
        "%SystemRoot%\System32\choice.exe" /C YN /M "Use this installation"
        if errorlevel 3 goto finish
        if not errorlevel 2 (
            set "JARVIS_FOUND=%%~fD"
            goto launch
        )
    )
)
goto finish
:extract
echo Extract the entire ZIP first. Keep the scripts folder beside this launcher.
goto finish
:missing
echo Could not locate an installed JARVIS Hardware Test kit for this Windows user.
echo Sign in as the user who installed the kit or run Install Windows Test.cmd first.
goto finish
:failed
echo JARVIS could not finish normally. Check the messages above and the Results folder.
:finish
echo.
pause
