@echo off
chcp 65001 >nul
title AI AUTO EDITOR - instalar IA GPU
setlocal
cd /d "%~dp0"

echo ================================================================
echo  AI AUTO EDITOR - INSTALACAO DE IA LOCAL PARA NVIDIA
echo  Instala PyTorch CUDA, BEATs, Silero VAD, PySceneDetect e Ultralytics.
echo  Os modelos sao baixados separadamente pela aba Modelos.
echo ================================================================
echo.

set "PY=%~dp0.venv-build\Scripts\python.exe"
if not exist "%PY%" (
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3.12 -m venv "%~dp0.venv-build"
    ) else (
        where python >nul 2>nul
        if errorlevel 1 (
            echo ERRO: Python 3.12 nao encontrado.
            pause
            exit /b 1
        )
        python -m venv "%~dp0.venv-build"
    )
    if errorlevel 1 goto :erro
)
set "PY=%~dp0.venv-build\Scripts\python.exe"
"%PY%" -c "import sys; assert sys.version_info[:2] == (3,12), 'Este projeto requer Python 3.12'"
if errorlevel 1 goto :erro

echo [1/4] Atualizando pip...
"%PY%" -m pip install --upgrade pip wheel
if errorlevel 1 goto :erro

echo.
echo [2/4] Instalando PyTorch + TorchAudio com CUDA 12.8...
"%PY%" -m pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu128
if errorlevel 1 goto :erro

echo.
echo [3/4] Instalando dependencias extras do projeto...
"%PY%" -m pip install -r requirements-ai.txt
if errorlevel 1 goto :erro

echo.
echo [4/4] Instalando Ultralytics sem substituir OpenCV headless...
"%PY%" -m pip install --no-deps ultralytics
if errorlevel 1 goto :erro

echo.
echo Verificando CUDA...
"%PY%" -c "import torch; print('PyTorch:',torch.__version__); print('CUDA:',torch.version.cuda); print('GPU:',torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'NAO DISPONIVEL'); assert torch.cuda.is_available(), 'PyTorch nao detectou a GPU NVIDIA'"
if errorlevel 1 goto :erro

echo.
echo INSTALACAO CONCLUIDA.
echo Abra o aplicativo e baixe os modelos na aba Modelos.
pause
exit /b 0

:erro
echo.
echo FALHA NA INSTALACAO. Confira a mensagem acima e o driver NVIDIA.
pause
exit /b 1
