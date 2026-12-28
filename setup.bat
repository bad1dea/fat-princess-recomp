@echo off
rem Windows setup: put your .pkg and .rap files in the import folder, then double-click this file.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\windows\setup.ps1" %*
set code=%errorlevel%
if not defined CI pause
exit /b %code%
