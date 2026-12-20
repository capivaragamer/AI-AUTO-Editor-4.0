# -*- mode: python ; coding: utf-8 -*-
# PyInstaller: gera dist/AIAutoEditor/AIAutoEditor.exe (pasta com tudo dentro). O FFmpeg é copiado depois pelo build_exe.ps1.
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
datas, binaries, hidden = [(str(ROOT / "resources"), "resources")], [], []
# Os pacotes NVIDIA são essenciais para a transcrição CUDA no executável.
# Sem coletá-los, o ambiente de desenvolvimento pode usar a RTX 3070, mas o .exe
# pode sair sem as DLLs cuBLAS/cuDNN e cair silenciosamente para CPU.
packages = (
    "faster_whisper", "ctranslate2", "tokenizers", "onnxruntime", "av",
    "huggingface_hub", "pynvml",
    "nvidia.cublas", "nvidia.cudnn", "nvidia.cuda_runtime", "nvidia.nvjitlink",
)
for pkg in packages:
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hidden += h
    except Exception as exc:
        # Os componentes de IA são opcionais; os NVIDIA ausentes indicam que
        # requirements-gpu.txt não foi instalado e a transcrição usará CPU.
        print(f"[PyInstaller] pacote opcional não coletado ({pkg}): {exc}")
hidden += collect_submodules("ui") + collect_submodules("timeline") + ["PySide6.QtMultimedia", "PySide6.QtTest"]

a = Analysis([str(ROOT / "main.py")], pathex=[str(ROOT)], binaries=binaries, datas=datas, hiddenimports=hidden,
             excludes=["tkinter", "matplotlib", "torch", "scipy", "pytest", "tests"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="AIAutoEditor", icon=str(ROOT / "resources" / "icons" / "app.ico"),
          console=False, disable_windowed_traceback=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="AIAutoEditor")
