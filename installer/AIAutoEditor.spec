# -*- mode: python ; coding: utf-8 -*-
# PyInstaller: gera dist/AIAutoEditor/AIAutoEditor.exe (pasta com tudo dentro). O FFmpeg é copiado depois pelo build_exe.ps1.
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
datas, binaries, hidden = [(str(ROOT / "resources"), "resources")], [], []
for pkg in ("faster_whisper", "ctranslate2", "tokenizers", "onnxruntime", "av", "huggingface_hub", "pynvml",
            "torch", "torchaudio", "torchvision", "silero_vad", "ultralytics", "scenedetect", "scipy",
            "lap", "ultralytics_thop", "matplotlib", "pandas", "seaborn", "cpuinfo",
            "yaml", "requests", "tqdm", "polars", "safetensors",
            # Dependências CUDA instaladas como pacotes separados pelo PyTorch/cuDNN.
            "nvidia.cublas", "nvidia.cuda_cupti", "nvidia.cuda_nvrtc", "nvidia.cuda_runtime",
            "nvidia.cudnn", "nvidia.cufft", "nvidia.curand", "nvidia.cusolver",
            "nvidia.cusparse", "nvidia.cusparselt", "nvidia.nvjitlink", "nvidia.nvtx"):
    try:
        d, b, h = collect_all(pkg)
        datas += d; binaries += b; hidden += h
    except Exception:
        pass                                   # pacote opcional ausente: o aplicativo cai no modo "fala por energia"
hidden += (collect_submodules("ui") + collect_submodules("timeline") + collect_submodules("ai.vendor.beats")
           + ["PySide6.QtMultimedia", "PySide6.QtTest"])

a = Analysis([str(ROOT / "main.py")], pathex=[str(ROOT)], binaries=binaries, datas=datas, hiddenimports=hidden,
             excludes=["tkinter", "pytest", "tests"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="AIAutoEditor", icon=str(ROOT / "resources" / "icons" / "app.ico"),
          console=False, disable_windowed_traceback=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="AIAutoEditor")
