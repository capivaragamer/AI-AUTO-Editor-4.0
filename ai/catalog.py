"""Catálogo de modelos de IA (aba Modelos): o que existe, o que está instalado, quanto consome e se cabe neste computador."""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from ai.ollama import OllamaClient
from analysis.speech import whisper_installed
from app import paths
from hardware.detect import HardwareInfo


@dataclass
class ModelEntry:
    key: str
    kind: str                  # whisper | ollama
    title: str
    purpose: str
    size_gb: float
    vram_gb: float
    speed: str
    installed: bool = False
    compat: str = "ok"         # ok | pesado | sem_gpu
    note: str = ""


WHISPER_MODELS = [
    ("tiny", "Rápido, só para teste", 0.08, 0.5, "~60x tempo real"),
    ("base", "Leve; boa para PCs sem GPU", 0.15, 0.7, "~40x"),
    ("small", "Equilíbrio entre velocidade e precisão", 0.5, 1.2, "~20x"),
    ("medium", "Boa precisão em português", 1.5, 2.8, "~10x"),
    ("large-v3-turbo", "Quase a precisão do large, muito mais rápido (recomendado na RTX 3070)", 1.6, 3.4, "~25x"),
    ("large-v3", "Máxima precisão (mais lento)", 3.1, 5.2, "~8x"),
]
OLLAMA_MODELS = [
    ("qwen2.5:7b", "Contexto das falas e classificação dos momentos (padrão)", 4.7, 5.5, "~40 tokens/s"),
    ("qwen2.5:3b", "Versão leve para GPUs menores", 1.9, 2.8, "~80 tokens/s"),
]


def whisper_dir() -> Path:
    d = paths.models_dir() / "whisper"
    d.mkdir(parents=True, exist_ok=True)
    return d


def whisper_is_installed(name: str) -> bool:
    patterns = {"large-v3-turbo": ["*large-v3-turbo*"]}.get(name, [f"*faster-whisper-{name}"])
    return any(any(whisper_dir().glob(p)) for p in patterns)


def catalog(hw: HardwareInfo, vram_budget_gb: float, ollama: OllamaClient | None = None) -> list[ModelEntry]:
    out: list[ModelEntry] = []
    for key, purpose, size, vram, speed in WHISPER_MODELS:
        e = ModelEntry(key, "whisper", f"Whisper {key}", purpose, size, vram, speed, whisper_is_installed(key))
        if not hw.gpu.present:
            e.compat, e.note = "sem_gpu", "Sem GPU NVIDIA: roda na CPU (mais lento)."
        elif vram > vram_budget_gb:
            e.compat, e.note = "pesado", f"Precisa de ~{vram:.1f} GB de VRAM; seu limite configurado é {vram_budget_gb:.1f} GB."
        out.append(e)
    have = {m.get("name", "") for m in (ollama.installed_models() if ollama else [])}
    for key, purpose, size, vram, speed in OLLAMA_MODELS:
        e = ModelEntry(key, "ollama", key, purpose, size, vram, speed, key in have or any(h.startswith(key.split(":")[0] + ":") and key.split(":")[1] in h for h in have))
        if not hw.gpu.present:
            e.compat, e.note = "sem_gpu", "Sem GPU NVIDIA: o Ollama usará a CPU (lento)."
        elif vram > vram_budget_gb:
            e.compat, e.note = "pesado", f"Precisa de ~{vram:.1f} GB de VRAM; limite configurado {vram_budget_gb:.1f} GB."
        out.append(e)
    return out


def download_whisper(name: str, token=None, progress=None) -> str:
    """Baixa o modelo Whisper (exige internet na primeira vez). Depois funciona 100% offline."""
    if not whisper_installed():
        raise RuntimeError("O pacote faster-whisper não está instalado nesta versão do aplicativo.")
    from faster_whisper.utils import download_model  # type: ignore
    if progress:
        progress(0.05, f"Baixando Whisper {name}…")
    target = name if name != "large-v3-turbo" else "large-v3-turbo"
    path = download_model(target, cache_dir=str(whisper_dir()))
    if progress:
        progress(1.0, "Pronto")
    return str(path)


def disk_free_gb(path: Path | None = None) -> float:
    return shutil.disk_usage(path or paths.data_home()).free / 2**30
