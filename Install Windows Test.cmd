@echo off
setlocal EnableExtensions DisableDelayedExpansion
title JARVIS - Windows hardware setup
echo JARVIS hardware test for Windows 10 or 11, 64-bit Intel or AMD
echo This creates a private Python 3.11 environment in Local AppData.
echo Internet is required. No administrator access or API keys are needed.
echo No microphone access occurs during setup.
echo.
if not defined LOCALAPPDATA goto failed
if /i "%PROCESSOR_ARCHITECTURE%"=="AMD64" goto supported
if /i "%PROCESSOR_ARCHITEW6432%"=="AMD64" goto supported
echo Unsupported processor. This installer requires x64 Windows.
goto failed
:supported
set "JH_SOURCE=%~dp0"
if not exist "%JH_SOURCE%scripts\windows_test_kit.py" goto extract
if not exist "%JH_SOURCE%requirements.txt" goto extract
set "JH_ID=%RANDOM%-%RANDOM%-%RANDOM%"
set "JH_BASE=%LOCALAPPDATA%\JarvisTest\%JH_ID%"
mkdir "%JH_BASE%" || goto failed
set "UV_PYTHON_INSTALL_DIR=%JH_BASE%\python"
set "UV_PYTHON_BIN_DIR=%JH_BASE%\bin"
set "UV_NO_MODIFY_PATH=1"
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
echo [1/4] Verifying the Python installer...
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; $zip=Join-Path $env:JH_BASE 'uv.zip'; $bundled=Join-Path $env:JH_SOURCE 'vendor\uv.zip'; if(Test-Path -LiteralPath $bundled){Copy-Item -LiteralPath $bundled -Destination $zip}else{[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; $ProgressPreference='SilentlyContinue'; Invoke-WebRequest -UseBasicParsing -Uri 'https://files.pythonhosted.org/packages/bf/58/06a44d31faa6c149eb8ff52b5f8788a1a7ab49a99600d648c49c96d0f53d/uv-0.14.0-py3-none-win_amd64.whl' -OutFile $zip}; if((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne 'bf2aa77b0798ddc74520593c4a89f37deca603761eec08a792587a934f42ecb3'){throw 'uv checksum mismatch'}; Add-Type -AssemblyName System.IO.Compression.FileSystem; [IO.Compression.ZipFile]::ExtractToDirectory($zip,(Join-Path $env:JH_BASE 'bootstrap'))"
if errorlevel 1 goto failed
echo [2/4] Preparing Python 3.11...
"%JH_BASE%\bootstrap\uv-0.14.0.data\scripts\uv.exe" --no-config venv --managed-python --python 3.11 --seed "%JH_BASE%\env"
if errorlevel 1 goto failed
echo [3/4] Installing JARVIS packages. This may take several minutes...
"%JH_BASE%\env\Scripts\python.exe" -I -m pip --isolated install --disable-pip-version-check -r "%JH_SOURCE%requirements.txt" -c "%JH_SOURCE%constraints-win311.txt"
if errorlevel 1 goto failed
"%JH_BASE%\env\Scripts\python.exe" -I -m pip --isolated check
if errorlevel 1 goto failed
echo [4/4] Checking offline speech and creating the Desktop folder...
"%JH_BASE%\env\Scripts\python.exe" -I -X utf8 "%JH_SOURCE%scripts\windows_test_kit.py" install
if errorlevel 1 goto failed
echo Setup finished. Open the new Desktop folder and double-click Start tests.cmd
pause
exit /b 0
:extract
echo Right-click the ZIP and choose Extract All before starting this file.
:failed
echo Setup did not finish. Read the error above. No automatic retry or startup was enabled.
if defined JH_BASE echo Incomplete installation folder "%JH_BASE%"
pause
exit /b 1
