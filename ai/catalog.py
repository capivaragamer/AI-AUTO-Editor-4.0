"""Catálogo de modelos de IA (aba Modelos): o que existe, o que está instalado, quanto consome e se cabe neste computador."""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from ai.ollama import OllamaClient
from ai.beats import checkpoint_path, download_checkpoint as download_beats_checkpoint
from ai.yolo import checkpoint_path as yolo_checkpoint_path, download_checkpoint as download_yolo_checkpoint
from analysis.speech import whisper_installed
from app import paths
from hardware.detect import HardwareInfo


@dataclass
class ModelEntry:
    key: str
    kind: str                  # whisper | ollama | vision | thinking | beats | yolo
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
# GGUF multimodais oficiais Qwen. O modelo e o projetor visual são baixados pelo Ollama.
# Estimativa de VRAM inclui pesos + margem mínima para contexto; use somente sob demanda.
VISION_MODELS = [
    ("vision", "hf.co/Qwen/Qwen3-VL-8B-Instruct-GGUF:Q4_K_M", "Qwen3-VL 8B Instruct — revisão visual de quadros", 6.2, 7.2, "Sob demanda · 3 quadros/trecho"),
    ("thinking", "hf.co/Qwen/Qwen3-VL-8B-Thinking-GGUF:Q4_K_M", "Qwen3-VL 8B Thinking — segunda opinião em casos difíceis", 6.2, 7.2, "Sob demanda · raciocínio"),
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
    for kind, key, purpose, size, vram, speed in VISION_MODELS:
        installed = key in have
        e = ModelEntry(key, kind, key.split("/")[-1], purpose, size, vram, speed, installed)
        e.note = ("Pesado para o limite atual. O Q4_K_M ocupa cerca de 5,03 GB e o projetor visual cerca de 1,16 GB; "
                  "o contexto também usa VRAM. O Ollama pode descarregar parte das camadas para a RAM. "
                  "O aplicativo só chama este modelo na segunda passada e descarrega o outro modelo antes.")
        if not hw.gpu.present:
            e.compat, e.note = "sem_gpu", "Sem GPU NVIDIA: o modelo pode funcionar em CPU, mas será muito lento. " + e.note
        elif vram > vram_budget_gb:
            e.compat = "pesado"
        out.append(e)
    bp = checkpoint_path()
    beats_installed = bp.is_file() and bp.stat().st_size > 300 * 1024 * 1024
    beats = ModelEntry("beats_iter3_plus_AS2M_cpt2", "beats", "BEATs iter3+ AS2M (cpt2)",
                       "Classificação de tiros, explosões, fala, música, risadas e veículos", 0.36, 0.8,
                       "Janelas de 2 s · GPU", beats_installed)
    beats.note = "Execute INSTALAR_IA_GPU.bat antes do download; o checkpoint é baixado uma vez e validado por SHA-256."
    if not hw.gpu.present:
        beats.compat, beats.note = "sem_gpu", "Sem GPU NVIDIA: BEATs ainda pode rodar na CPU, mas será mais lento. " + beats.note
    out.append(beats)
    yp = yolo_checkpoint_path()
    yolo_installed = yp.is_file() and yp.stat().st_size > 100 * 1024 * 1024
    yolo = ModelEntry("yolo11x", "yolo", "YOLO11x + ByteTrack",
                      "Rastreia aviões e veículos em quadros de momentos ambíguos", 0.11, 2.2,
                      "6 quadros/trecho · GPU", yolo_installed)
    yolo.note = "Execute INSTALAR_IA_GPU.bat antes do download. O rastreamento roda antes do Qwen para liberar VRAM."
    if not hw.gpu.present:
        yolo.compat, yolo.note = "sem_gpu", "Sem GPU NVIDIA: o rastreamento pode funcionar na CPU, mas será lento. " + yolo.note
    elif yolo.vram_gb > vram_budget_gb:
        yolo.compat, yolo.note = "pesado", "Rastreamento pesado; é executado separado de BEATs e Qwen para liberar VRAM. " + yolo.note
    out.append(yolo)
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
