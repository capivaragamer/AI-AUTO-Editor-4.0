@echo off
chcp 65001 >nul
title AI AUTO EDITOR - gerar executavel
echo ================================================================
echo  Gera o AI AUTO EDITOR para Windows (dist\AIAutoEditor\AIAutoEditor.exe)
echo  Precisa de: Python 3.12 (64 bits) e internet na primeira vez.
echo  Para incluir BEATs, Silero, YOLO e PySceneDetect no executavel:
echo  execute INSTALAR_IA_GPU.bat ANTES deste arquivo (download grande).
echo ================================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer\build_exe.ps1" %*
echo.
pause
