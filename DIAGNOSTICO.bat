@echo off
chcp 65001 >nul
title AI AUTO EDITOR - diagnostico
echo Rodando o autoteste da interface (com o Qt real). Pode demorar 1-3 minutos...
if exist "%~dp0dist\AIAutoEditor\AIAutoEditor.exe" (
  "%~dp0dist\AIAutoEditor\AIAutoEditor.exe" --selftest
) else if exist "%~dp0.venv-build\Scripts\python.exe" (
  "%~dp0.venv-build\Scripts\python.exe" "%~dp0main.py" --selftest
) else (
  python "%~dp0main.py" --selftest
)
echo.
echo O relatorio completo fica em %%APPDATA%%\AIAutoEditor\logs\autoteste_relatorio.txt
pause
