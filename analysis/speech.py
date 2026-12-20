"""Análise de FALA.

* FasterWhisperBackend: transcrição local (GPU/CPU) com timestamps de PALAVRAS. É uma das fontes de informação,
  nunca a única (ação, humor e eventos continuam sendo detectados sem falas).
* Sem Whisper (não instalado / modelo não baixado / sem VRAM): usamos a fala detectada por energia no áudio
  (sem texto), e o aplicativo avisa claramente que a transcrição não está ativa.
* text_cues(): pistas no texto (risada, exclamação, reação, termos de ação) usadas na classificação.
"""
from __future__ import annotations

import gc
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from app.tasks import CancelToken

log = logging.getLogger("aae.speech")


@dataclass
class Word:
    start: float
    end: float
    text: str
    prob: float = 1.0

    def to_dict(self) -> dict:
        return {"s": round(self.start, 3), "e": round(self.end, 3), "w": self.text, "p": round(self.prob, 3)}

    @classmethod
    def from_dict(cls, d: dict) -> "Word":
        return cls(d["s"], d["e"], d["w"], d.get("p", 1.0))


@dataclass
class SpeechSegment:
    start: float
    end: float
    text: str = ""
    words: list[Word] = field(default_factory=list)
    avg_logprob: float = 0.0
    no_speech_prob: float = 0.0
    source: str = "whisper"            # whisper | energy

    def to_dict(self) -> dict:
        return {"s": round(self.start, 3), "e": round(self.end, 3), "t": self.text, "w": [w.to_dict() for w in self.words],
                "lp": round(self.avg_logprob, 3), "ns": round(self.no_speech_prob, 3), "src": self.source}

    @classmethod
    def from_dict(cls, d: dict) -> "SpeechSegment":
        return cls(d["s"], d["e"], d.get("t", ""), [Word.from_dict(w) for w in d.get("w", [])], d.get("lp", 0.0), d.get("ns", 0.0), d.get("src", "whisper"))


@dataclass
class SpeechResult:
    segments: list[SpeechSegment]
    source: str                         # whisper | energy | none
    model: str = ""
    warning: str = ""

    @property
    def has_text(self) -> bool:
        return self.source == "whisper"


# ------------------------------------------------------------------------------ pistas de texto
_LAUGH = re.compile(r"\b(k{3,}|(?:ha){2,}|(?:he){2,}|(?:rs){2,}|hahaha\w*|kkk\w*)\b|\[?\(?risos?\)?\]?", re.I)
_REACT = re.compile(r"\b(meu deus|nossa|caramba|caraca|credo|socorro|n[aã]o acredito|que isso|o que foi isso|olha (isso|aquilo)|"
                    r"ficou louco|surreal|inacredit[aá]vel|que (loucura|absurdo|bizarro)|pelo amor|ai ai|eita|uau|puta que|porra|caralho|merda|pqp)\b", re.I)
_ACTION = re.compile(r"\b(matei|matou|mataram|morri|morreu|explodiu|explodir|explos[aã]o|bomba|granada|c4|tiro|atira|atirando|"
                     r"avi[aã]o|helic[oó]ptero|tanque|ve[ií]culo|carro|bateu|capotou|caiu|cai|queda|inimigo|cuidado|corre|pega|"
                     r"headshot|kill|killstreak|squad|revive|reviv)\w*\b", re.I)
_BAD_SEGMENTS = ("legendas pela comunidade", "amara.org", "obrigado por assistir", "inscreva-se no canal", "www.")


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").strip()


def text_cues(text: str) -> dict:
    t = _norm(text)
    return {"laugh": bool(_LAUGH.search(t)), "react": len(_REACT.findall(t)), "action": len(_ACTION.findall(t)),
            "exclaim": t.count("!"), "question": t.count("?"), "words": len(t.split())}


def is_hallucination(seg: SpeechSegment) -> bool:
    t = seg.text.lower().strip()
    if not t:
        return True
    if any(b in t for b in _BAD_SEGMENTS) and seg.no_speech_prob > 0.3:
        return True
    if seg.no_speech_prob > 0.7 and seg.avg_logprob < -1.0:
        return True
    words = t.split()
    return len(words) >= 6 and len(set(words)) <= 2                # "e e e e e e": repetição típica de alucinação


# ------------------------------------------------------------------------------ Faster-Whisper
WHISPER_ALIASES = {"large-v3-turbo": ["large-v3-turbo", "deepdml/faster-whisper-large-v3-turbo-ct2"]}


def whisper_installed() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


class FasterWhisperBackend:
    name = "faster-whisper"

    def __init__(self, model_name: str = "small", device: str = "cpu", compute_type: str = "int8", language: str = "pt",
                 download_root: Path | None = None, gate=None, model_factory: Callable | None = None, beam_size: int = 1) -> None:
        self.model_name, self.device, self.compute, self.language = model_name, device, compute_type, language
        self.download_root = download_root
        self.gate = gate
        self._factory = model_factory
        self.beam_size = beam_size

    def available(self) -> tuple[bool, str]:
        if self._factory:
            return True, ""
        if not whisper_installed():
            return False, "O Faster-Whisper não está instalado nesta versão do aplicativo."
        return True, ""

    def _load(self):
        if self._factory:
            return self._factory(self.model_name, self.device, self.compute)
        from faster_whisper import WhisperModel  # type: ignore
        last = None
        for name in WHISPER_ALIASES.get(self.model_name, [self.model_name]):
            try:
                return WhisperModel(name, device=self.device, compute_type=self.compute,
                                    download_root=str(self.download_root) if self.download_root else None)
            except Exception as exc:  # noqa: BLE001
                last = exc
                if self.device == "cuda" and "out of memory" in str(exc).lower():
                    break
        raise RuntimeError(f"Não consegui carregar o modelo Whisper “{self.model_name}” ({self.device}): {last}")

    def transcribe(self, audio: np.ndarray, duration: float, token: CancelToken | None = None,
                   progress: Callable[[float], None] | None = None) -> list[SpeechSegment]:
        ctx = self.gate.use("whisper") if (self.gate and self.device == "cuda") else _Nullctx()
        with ctx:
            model = self._load()
            try:
                segs, _info = model.transcribe(audio, language=self.language or None, beam_size=self.beam_size, word_timestamps=True,
                                               vad_filter=True, vad_parameters={"min_silence_duration_ms": 500},
                                               condition_on_previous_text=False)
                out: list[SpeechSegment] = []
                for s in segs:
                    if token:
                        token.check()
                    words = [Word(float(w.start), float(w.end), str(w.word).strip(), float(getattr(w, "probability", 1.0)))
                             for w in (getattr(s, "words", None) or []) if w.start is not None]
                    seg = SpeechSegment(float(s.start), float(s.end), _norm(s.text), words, float(getattr(s, "avg_logprob", 0.0)),
                                        float(getattr(s, "no_speech_prob", 0.0)), "whisper")
                    if not is_hallucination(seg):
                        out.append(seg)
                    if progress and duration > 0:
                        progress(min(0.99, float(s.end) / duration))
                return out
            finally:
                del model
                gc.collect()                       # libera a VRAM para o Ollama/exportação


class _Nullctx:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def energy_segments(intervals: list[tuple[float, float]]) -> list[SpeechSegment]:
    return [SpeechSegment(a, b, "", [], 0.0, 0.0, "energy") for a, b in intervals]


def merge_speech(segments: list[SpeechSegment], gap: float = 1.2) -> list[SpeechSegment]:
    """Une falas separadas por pausas curtas (uma 'fala' contínua para efeito de corte/contexto)."""
    out: list[SpeechSegment] = []
    for s in sorted(segments, key=lambda s: s.start):
        if out and s.start - out[-1].end <= gap:
            p = out[-1]
            out[-1] = SpeechSegment(p.start, max(p.end, s.end), (p.text + " " + s.text).strip(), p.words + s.words,
                                    min(p.avg_logprob, s.avg_logprob), max(p.no_speech_prob, s.no_speech_prob), p.source)
        else:
            out.append(s)
    return out
