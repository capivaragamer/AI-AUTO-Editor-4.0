@echo off
chcp 65001 >nul
title AI AUTO EDITOR - modo desenvolvimento
echo (Modo DESENVOLVIMENTO: abre o programa a partir do codigo. O aplicativo final e o executavel gerado por GERAR_EXECUTAVEL.bat)
if not exist "%~dp0.venv-build\Scripts\python.exe" (
  py -3.12 -m venv "%~dp0.venv-build" && "%~dp0.venv-build\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt"
)
set PATH=%~dp0installer\ffmpeg;%PATH%
"%~dp0.venv-build\Scripts\python.exe" "%~dp0main.py"
pause
