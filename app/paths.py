"""Caminhos do aplicativo (código, recursos, dados do usuário). Funciona no código-fonte e no executável (PyInstaller)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from app.version import APP_ID


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_root() -> Path:
    """Pasta onde ficam resources/ (no executável, a pasta de dados do PyInstaller)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def exe_dir() -> Path:
    """Pasta do executável (onde o instalador coloca ffmpeg/)."""
    return Path(sys.executable).parent if is_frozen() else app_root()


def resource_path(*parts: str) -> Path:
    return app_root().joinpath("resources", *parts)


def data_home() -> Path:
    """Dados do usuário (projetos, cache, histórico, logs). AIAE_HOME sobrescreve (usado nos testes)."""
    env = os.environ.get("AIAE_HOME")
    if env:
        p = Path(env)
    elif os.name == "nt":
        p = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")) / APP_ID
    else:
        p = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / APP_ID
    p.mkdir(parents=True, exist_ok=True)
    return p


def _sub(name: str) -> Path:
    p = data_home() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def projects_dir() -> Path: return _sub("projects")
def cache_dir() -> Path: return _sub("cache")
def history_dir() -> Path: return _sub("history")      # separado do cache: limpar cache NÃO apaga o histórico
def logs_dir() -> Path: return _sub("logs")
def models_dir() -> Path: return _sub("models")
def exports_dir() -> Path: return _sub("exports")
def backups_dir() -> Path: return _sub("backups")
def settings_file() -> Path: return data_home() / "settings.json"
