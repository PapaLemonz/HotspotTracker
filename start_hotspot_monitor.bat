@echo off
REM ============================================================
REM  Hotspot Monitor - Launcher
REM  Launches the app in the background using pythonw (no console)
REM ============================================================
setlocal

cd /d "%~dp0"

REM Locate python (prefer python launcher, then python on PATH)
set "PYTHON_CMD="
where py >nul 2>nul && set "PYTHON_CMD=py -3"
if not defined PYTHON_CMD (
    where python >nul 2>nul && set "PYTHON_CMD=python"
)

if not defined PYTHON_CMD (
    echo Python was not found on your PATH.
    echo Install Python from https://www.python.org and re-run this file.
    pause
    exit /b 1
)

REM Run directly (the app itself re-spawns under pythonw if available,
REM otherwise this keeps a console window open - see README).
%PYTHON_CMD% hotspot_monitor.py
