"""Utilidades de teste: caminhos, projeto de exemplo, e geração de mídia SINTÉTICA com eventos em tempos conhecidos."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Dados do app isolados para os testes (nunca toca nos dados reais do usuário)
_TMP_HOME = tempfile.mkdtemp(prefix="aae_test_home_")
os.environ["AIAE_HOME"] = _TMP_HOME

from editor.model import MediaRef, Project, ProjectSettings  # noqa: E402


def make_media(mid: str, kind: str = "video", duration: float = 120.0, fps: float = 60.0, audio: bool = True,
               w: int = 1920, h: int = 1080) -> MediaRef:
    return MediaRef(id=mid, path=f"/fake/{mid}.mp4", name=f"{mid}.mp4", kind=kind, duration=duration, width=w, height=h,
                    fps=fps, has_video=kind != "audio", has_audio=audio if kind != "image" else False,
                    sample_rate=48000 if audio else 0, channels=2 if audio else 0, fingerprint=f"fp-{mid}")


def make_project(fps_num: int = 60) -> Project:
    p = Project("teste", ProjectSettings(fps_num=fps_num, fps_den=1))
    p.add_media(make_media("m1", "video", 120))
    p.add_media(make_media("m2", "video", 60, fps=30))
    p.add_media(make_media("img", "image", 0, audio=False))
    p.add_media(make_media("mus", "audio", 90))
    return p


class Base(unittest.TestCase):
    pass
