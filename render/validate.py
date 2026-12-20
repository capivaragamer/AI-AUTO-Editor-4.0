"""Verificação do arquivo FINAL: só dizemos "concluído" se ele existe, abre, tem a duração/quadros/áudio esperados e decodifica até o fim."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from media import ffmpeg_tools as ff


@dataclass
class Validation:
    ok: bool
    problems: list[str] = field(default_factory=list)
    info: dict = field(default_factory=dict)


def _frac(s: str) -> float:
    try:
        return float(Fraction(s))
    except (ValueError, ZeroDivisionError):
        return 0.0


def validate_output(path: Path, *, duration: float, width: int, height: int, fps: float, frames: int, has_audio: bool,
                    codec: str = "") -> Validation:
    problems: list[str] = []
    info: dict = {}
    path = Path(path)
    if not path.exists() or path.stat().st_size < 1024:
        return Validation(False, ["O arquivo final não existe ou está vazio."], {})
    info["size"] = path.stat().st_size
    try:
        r = ff.run(["ffprobe", "-v", "error", "-count_packets", "-print_format", "json", "-show_format", "-show_streams", str(path)], timeout=180)
        d = json.loads(r.stdout)
    except Exception as exc:  # noqa: BLE001
        return Validation(False, [f"O arquivo final não pôde ser aberto: {exc}"], info)
    vs = [s for s in d.get("streams", []) if s.get("codec_type") == "video"]
    aus = [s for s in d.get("streams", []) if s.get("codec_type") == "audio"]
    if len(vs) != 1:
        problems.append("O arquivo final não tem exatamente um fluxo de vídeo.")
        return Validation(False, problems, info)
    v = vs[0]
    info.update(video_codec=v.get("codec_name"), width=v.get("width"), height=v.get("height"), fps=_frac(v.get("avg_frame_rate", "0")),
                duration=float(d.get("format", {}).get("duration", 0) or 0))
    if codec and v.get("codec_name") != codec:
        problems.append(f"Codec inesperado: {v.get('codec_name')} (esperado {codec}).")
    if (v.get("width"), v.get("height")) != (width, height):
        problems.append(f"Resolução {v.get('width')}x{v.get('height')} em vez de {width}x{height}.")
    if abs(info["fps"] - fps) / fps > 0.005:
        problems.append(f"FPS {info['fps']:.3f} em vez de {fps:.3f}.")
    nb = v.get("nb_read_packets")
    info["frames"] = int(nb) if nb and str(nb).isdigit() else None
    if info["frames"] is not None and info["frames"] != frames:
        problems.append(f"O vídeo tem {info['frames']} quadros; o esperado eram {frames}.")
    tol = max(0.25, 2.5 / fps)
    if abs(info["duration"] - duration) > tol:
        problems.append(f"Duração {info['duration']:.2f}s; o esperado era {duration:.2f}s.")
    if has_audio:
        if not aus:
            problems.append("O arquivo final ficou sem áudio.")
        else:
            ad = float(aus[0].get("duration") or info["duration"])
            info.update(audio_codec=aus[0].get("codec_name"), audio_duration=ad, sample_rate=int(aus[0].get("sample_rate", 0) or 0))
            if abs(ad - duration) > 0.25:
                problems.append(f"O áudio tem {ad:.2f}s e o vídeo {duration:.2f}s (fora de sincronia).")
    # decodifica o começo e o fim: pega arquivo truncado/corrompido que o ffprobe sozinho não vê
    for ss in (0.0, max(0.0, duration - 1.0)):
        res = ff.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{ss:.3f}", "-i", str(path), "-t", "1.5", "-f", "null", "-"], timeout=180, check=False)
        if res.returncode != 0 or res.stderr.strip():
            problems.append(f"Erro ao decodificar o arquivo a partir de {ss:.1f}s: {res.stderr.strip()[:160]}")
            break
    return Validation(not problems, problems, info)
