"""Preferências do aplicativo (JSON, gravação atômica, tolerante a chaves novas/antigas)."""
from __future__ import annotations

import dataclasses
import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, get_type_hints

from app import paths


@dataclass
class UiSettings:
    language: str = "pt-BR"
    ui_scale: float = 1.0
    animations: bool = True
    tooltips: bool = True
    show_telemetry: bool = True
    timeline_lane_height: int = 46
    show_mascot: bool = True


@dataclass
class PerformanceSettings:
    turbo: bool = False
    max_cpu_percent: int = 85          # teto de uso de CPU nas tarefas pesadas
    max_ram_gb: float = 20.0
    max_vram_gb: float = 6.5           # reserva ~1,5 GB para o Windows/telas na RTX 3070 de 8 GB
    analysis_workers: int = 0          # 0 = automático
    decode_hwaccel: bool = True
    background_priority: bool = True   # tarefas pesadas com prioridade abaixo do normal: o PC continua utilizável


@dataclass
class AiSettings:
    whisper_model: str = "auto"        # auto | tiny | base | small | medium | large-v3 | large-v3-turbo
    whisper_language: str = "pt"
    whisper_enabled: bool = True
    use_ollama: bool = True
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b"
    ollama_vision_model: str = ""
    ollama_thinking_model: str = ""
    beats_enabled: bool = False
    silero_vad_enabled: bool = True
    scene_detector_enabled: bool = True
    yolo_enabled: bool = False
    auto_analyze: bool = True          # analisar sozinho ao importar um vídeo
    action_sensitivity: int = 50       # 0..100
    focus: str = "balanced"            # balanced | action | speech | humor


@dataclass
class MontageSettings:
    target_seconds: float = 300.0
    style: str = "balanced"            # dynamic | balanced | cinematic
    order: str = "chronological"       # chronological | rhythm
    avoid_used: bool = True            # evitar partes já usadas em vídeos exportados
    allow_reuse_if_short: bool = False  # nunca reutiliza em silêncio: pergunta antes
    auto_generate: bool = True         # gerar a montagem inicial sozinho quando a análise termina e a timeline está vazia
    avoid_session_repeats: bool = True  # não repetir montagens que você já viu nesta sessão
    min_clip_seconds: float = 2.5
    max_clip_seconds: float = 18.0
    min_score: float = 28.0
    overlap_tolerance_s: float = 1.0   # tolerância ao comparar com o histórico
    overlap_ratio: float = 0.2         # fração sobreposta que já conta como "repetido"


@dataclass
class AudioSettings:
    sample_rate: int = 48000
    ducking_enabled: bool = False
    ducking_db: float = -10.0
    ducking_attack_s: float = 0.12
    ducking_release_s: float = 0.55
    music_default_db: float = -12.0
    peak_protection: bool = True       # só atua se a soma passaria de 0 dBFS (nunca mexe em timbre)
    export_audio_kbps: int = 320


@dataclass
class ExportSettings:
    preset: str = "1080p"              # 720p | 1080p | 1440p | 2160p | source
    fps: float = 0.0                   # 0 = igual ao projeto
    codec: str = "h264"                # h264 | h265
    encoder: str = "auto"              # auto | nvenc | cpu
    quality: str = "max"               # max | high | balanced | small
    container: str = "mp4"
    out_dir: str = ""


@dataclass
class CacheSettings:
    max_gb: float = 30.0
    auto_cleanup: bool = True


@dataclass
class ProxySettings:
    auto: bool = True
    height: int = 540
    when_taller_than: int = 1080


@dataclass
class AutosaveSettings:
    enabled: bool = True
    interval_s: int = 45
    keep_backups: int = 12


DEFAULT_SHORTCUTS = {
    "play_pause": "Space", "split": "S", "delete": "Delete", "duplicate": "Ctrl+D",
    "undo": "Ctrl+Z", "redo": "Ctrl+Y", "zoom_in": "Ctrl+=", "zoom_out": "Ctrl+-",
    "save": "Ctrl+S", "save_as": "Ctrl+Shift+S", "open": "Ctrl+O", "import": "Ctrl+I",
    "export": "Ctrl+E", "select_all": "Ctrl+A", "frame_back": "Left", "frame_fwd": "Right",
    "second_back": "Shift+Left", "second_fwd": "Shift+Right", "go_start": "Home", "go_end": "End",
    "toggle_snap": "N", "zoom_fit": "Shift+Z", "next_cut": "Down", "prev_cut": "Up",
}


@dataclass
class Settings:
    ui: UiSettings = field(default_factory=UiSettings)
    performance: PerformanceSettings = field(default_factory=PerformanceSettings)
    ai: AiSettings = field(default_factory=AiSettings)
    montage: MontageSettings = field(default_factory=MontageSettings)
    audio: AudioSettings = field(default_factory=AudioSettings)
    export: ExportSettings = field(default_factory=ExportSettings)
    cache: CacheSettings = field(default_factory=CacheSettings)
    proxy: ProxySettings = field(default_factory=ProxySettings)
    autosave: AutosaveSettings = field(default_factory=AutosaveSettings)
    shortcuts: dict = field(default_factory=lambda: dict(DEFAULT_SHORTCUTS))
    ffmpeg_path: str = ""
    last_open_dir: str = ""
    first_run_done: bool = False

    # ---------------------------------------------------------------- persistência
    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Settings":
        return _build(cls, data or {})

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        p = Path(path) if path else paths.settings_file()
        try:
            return cls.from_dict(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return cls()

    def save(self, path: Path | None = None) -> None:
        p = Path(path) if path else paths.settings_file()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, p)


def _build(cls, data: dict):
    """Cria o dataclass ignorando chaves desconhecidas e preenchendo as que faltam com o padrão."""
    hints = get_type_hints(cls)
    kwargs: dict[str, Any] = {}
    for f in dataclasses.fields(cls):
        if f.name not in data:
            continue
        val, typ = data[f.name], hints.get(f.name)
        if dataclasses.is_dataclass(typ) and isinstance(val, dict):
            kwargs[f.name] = _build(typ, val)
        elif f.name == "shortcuts" and isinstance(val, dict):
            merged = dict(DEFAULT_SHORTCUTS)
            merged.update({k: str(v) for k, v in val.items()})
            kwargs[f.name] = merged
        elif typ in (int, float, str, bool):
            try:
                kwargs[f.name] = typ(val)
            except (TypeError, ValueError):
                pass
        else:
            kwargs[f.name] = val
    return cls(**kwargs)


_lock = threading.Lock()
_instance: Settings | None = None


def get_settings() -> Settings:
    global _instance
    with _lock:
        if _instance is None:
            _instance = Settings.load()
        return _instance


def reset_settings_cache() -> None:
    global _instance
    with _lock:
        _instance = None
