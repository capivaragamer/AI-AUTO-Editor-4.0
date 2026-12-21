"""ORQUESTRADOR DA ANÁLISE.

Etapas: áudio (características) | imagem (1 passada do FFmpeg) | fala (Whisper ou energia) -> fusão -> contexto (Ollama).
Imagem e áudio/fala rodam em paralelo; cada etapa tem cache próprio (chave = impressão digital do conteúdo), então
mudar a sensibilidade ou o foco refaz só a fusão — em milissegundos.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from ai.context import ContextRefiner
from analysis import signals_audio as sa
from analysis import signals_visual as sv
from analysis.events import audio_events, speech_intervals
from analysis.moments import AnalysisOptions, MomentsResult, analyze_moments
from analysis.signals_audio import AudioFeatures
from analysis.signals_visual import VisualFeatures
from analysis.speech import FasterWhisperBackend, SpeechResult, SpeechSegment, energy_segments, whisper_installed
from app.tasks import CancelToken, Cancelled
from cache.manager import CacheManager
from editor.model import MediaRef, Moment
from hardware.tuning import Governor, Profile

log = logging.getLogger("aae.analysis")
ANALYSIS_VERSION = 7
Progress = Callable[[float, str], None]


@dataclass
class AnalysisReport:
    media_id: str
    result: MomentsResult
    speech: SpeechResult
    warnings: list[str] = field(default_factory=list)
    timings: dict = field(default_factory=dict)
    cached: dict = field(default_factory=dict)
    llm: dict = field(default_factory=dict)

    @property
    def moments(self) -> list[Moment]:
        return self.result.moments


class _Mux:
    """Junta o progresso de etapas paralelas em uma única barra real (soma ponderada)."""

    def __init__(self, weights: dict[str, float], cb: Progress | None) -> None:
        self.w, self.cb = weights, cb
        self.f = {k: 0.0 for k in weights}
        self.msg = ""
        self._lock = threading.Lock()

    def set(self, stage: str, frac: float, msg: str = "") -> None:
        with self._lock:
            self.f[stage] = max(self.f.get(stage, 0.0), min(1.0, frac))
            if msg:
                self.msg = msg
            total = sum(self.w[k] * self.f[k] for k in self.w) / max(sum(self.w.values()), 1e-9)
            msg = self.msg
        if self.cb:
            self.cb(min(0.995, total), msg)


class AnalysisPipeline:
    def __init__(self, cache: CacheManager, profile: Profile, ai_cfg, governor: Governor | None = None, gate=None,
                 speech_backend=None, refiner: ContextRefiner | None = None, models_dir: Path | None = None, vision_refiner=None, beats_backend=None, vad_backend=None, object_refiner=None) -> None:
        self.cache, self.profile, self.ai, self.governor, self.gate = cache, profile, ai_cfg, governor, gate
        self._backend = speech_backend
        self.refiner = refiner
        self.models_dir = models_dir
        self.vision_refiner = vision_refiner
        self.beats_backend = beats_backend
        self.vad_backend = vad_backend
        self.object_refiner = object_refiner

    # ---------------------------------------------------------------- cache
    def _feature_signature(self) -> dict:
        """Descreve as opções/modelos que alteram os sinais guardados no cache.

        Sem esta assinatura, desativar/trocar o BEATs podia continuar usando
        probabilidades antigas, porque o cache era validado apenas pela mídia.
        """
        backend = self.beats_backend
        if backend is None:
            beats = {"enabled": False}
        else:
            identity = getattr(backend, "cache_identity", None)
            if callable(identity):
                backend_id = identity()
            else:
                backend_id = {"backend": f"{type(backend).__module__}.{type(backend).__qualname__}"}
            beats = {"enabled": True, "identity": backend_id}
        return {
            "analysis_version": ANALYSIS_VERSION,
            "beats": beats,
            "scene_detector": bool(getattr(self.ai, "scene_detector_enabled", False)),
        }

    def _meta_ok(self, meta: dict, media: MediaRef) -> bool:
        return (
            meta.get("version") == ANALYSIS_VERSION
            and abs(meta.get("duration", -1) - media.duration) < 0.5
            and meta.get("feature_signature") == self._feature_signature()
        )

    def _load_features(self, media: MediaRef):
        f = self.cache.analysis(media.fingerprint)
        if not f.exists():
            return None, None
        try:
            with np.load(f, allow_pickle=False) as z:
                meta = json.loads(str(z["meta"]))
                if not self._meta_ok(meta, media):
                    return None, None
                a = v = None
                if meta.get("has_audio"):
                    a = AudioFeatures(meta["a_duration"], int(meta["a_n"]), {k[2:]: z[k] for k in z.files if k.startswith("a_")})
                if meta.get("has_visual"):
                    v = VisualFeatures(meta["v_duration"], int(meta["v_n"]), {k[2:]: z[k] for k in z.files if k.startswith("v_")}, z["cuts"])
                return a, v
        except Exception:
            f.unlink(missing_ok=True)
            return None, None

    def _save_features(self, media: MediaRef, a: AudioFeatures | None, v: VisualFeatures | None) -> None:
        arrs: dict[str, np.ndarray] = {}
        meta = {
            "version": ANALYSIS_VERSION,
            "duration": media.duration,
            "has_audio": a is not None,
            "has_visual": v is not None,
            "feature_signature": self._feature_signature(),
        }
        if a is not None:
            arrs.update({f"a_{k}": x for k, x in a.arrays.items()})
            meta.update(a_duration=a.duration, a_n=a.n)
        if v is not None:
            arrs.update({f"v_{k}": x for k, x in v.arrays.items()})
            arrs["cuts"] = v.cuts
            meta.update(v_duration=v.duration, v_n=v.n)
        tmp = self.cache.analysis(media.fingerprint).with_suffix(".tmp.npz")
        np.savez_compressed(tmp, meta=json.dumps(meta), **arrs)
        tmp.replace(self.cache.analysis(media.fingerprint))

    def _speech_file(self, media: MediaRef) -> Path:
        return self.cache.dir("analysis") / f"{media.fingerprint}.speech.json"

    def _load_speech(self, media: MediaRef, model: str) -> SpeechResult | None:
        f = self._speech_file(media)
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            if d.get("version") != ANALYSIS_VERSION or d.get("source") not in ("whisper", "silero-vad"):
                return None
            # Uma transcrição só é reutilizável se veio do mesmo modelo solicitado.
            # Evita manter texto antigo ao trocar small/turbo/large-v3 nas configurações.
            if str(d.get("model", "")) != str(model or ""):
                return None
            return SpeechResult([SpeechSegment.from_dict(x) for x in d["segments"]], d.get("source", "whisper"), d.get("model", ""))
        except (OSError, ValueError, KeyError):
            return None

    def _save_speech(self, media: MediaRef, sp: SpeechResult) -> None:
        if sp.source not in ("whisper", "silero-vad"):
            return
        d = {"version": ANALYSIS_VERSION, "source": sp.source, "model": sp.model, "segments": [s.to_dict() for s in sp.segments]}
        tmp = self._speech_file(media).with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._speech_file(media))

    # ---------------------------------------------------------------- execução
    def run(self, media: MediaRef, opts: AnalysisOptions | None = None, token: CancelToken | None = None,
            progress: Progress | None = None, use_cache: bool = True, use_llm: bool = True) -> AnalysisReport:
        token = token or CancelToken()
        opts = opts or AnalysisOptions()
        if media.kind not in ("video", "audio") or media.duration <= 0:
            raise ValueError("Só dá para analisar vídeos e áudios com duração.")
        warnings: list[str] = []
        timings: dict[str, float] = {}
        cached: dict[str, bool] = {}
        want_visual = media.kind == "video" and media.has_video
        want_audio = media.has_audio
        mux = _Mux({"audio": 0.10, "visual": 0.42 if want_visual else 0.0, "speech": 0.33 if want_audio else 0.0, "fuse": 0.08, "objects": 0.02, "llm": 0.03, "vision": 0.02}, progress)
        pace = (lambda: self.governor.pace(token)) if self.governor else (lambda: None)

        a, v = self._load_features(media) if use_cache else (None, None)
        have_a, have_v = a is not None or not want_audio, v is not None or not want_visual
        cached["features"] = bool(use_cache and have_a and have_v)
        if cached["features"]:
            mux.set("audio", 1.0, "Usando análise guardada…")
            mux.set("visual", 1.0)

        tmpdir = self.cache.tmp_dir()
        wav = tmpdir / "audio16k.wav"
        audio_ok = {"v": False}
        feature_dirty = {"v": False}

        def audio_branch():
            nonlocal a
            t0 = time.time()
            if want_audio and a is None:
                mux.set("audio", 0.02, "Extraindo o áudio…")
                if sa.decode_audio_16k(media.path, wav, token):
                    audio_ok["v"] = True
                    a = sa.audio_features(wav, token, lambda f: (mux.set("audio", f, "Analisando o áudio (eventos sonoros)…"), pace()))
                else:
                    warnings.append("Não consegui extrair o áudio deste vídeo.")
            elif want_audio:
                audio_ok["v"] = False
            if want_audio and a is not None and self.beats_backend is not None and not any(k.startswith("beats_") for k in a.arrays):
                available, why = self.beats_backend.available()
                if available:
                    if not wav.exists():
                        mux.set("audio", 0.82, "Extraindo áudio para classificar eventos BEATs…")
                        audio_ok["v"] = sa.decode_audio_16k(media.path, wav, token)
                    if wav.exists():
                        try:
                            mux.set("audio", 0.84, "Classificando tiros, explosões, fala e música com BEATs…")
                            extra = self.beats_backend.classify(wav, a.duration, token,
                                lambda f: mux.set("audio", 0.84 + 0.15 * f, "BEATs: classificando eventos acústicos…"))
                            for key, values in extra.items():
                                arr = np.asarray(values, dtype=np.float32).reshape(-1)
                                if arr.size != a.n:
                                    fixed = np.zeros(a.n, dtype=np.float32)
                                    fixed[:min(a.n, arr.size)] = arr[:a.n]
                                    arr = fixed
                                a.arrays[key] = arr
                            feature_dirty["v"] = True
                        except Cancelled:
                            raise
                        except Exception as exc:  # noqa: BLE001
                            warnings.append(f"BEATs não conseguiu classificar o áudio ({exc}); mantive os sinais tradicionais.")
                else:
                    warnings.append(f"BEATs não aplicado: {why}")
            mux.set("audio", 1.0)
            timings["audio"] = time.time() - t0

        def visual_branch():
            nonlocal v
            t0 = time.time()
            if want_visual and v is None:
                strip = self.cache.strip_dir(media.fingerprint)
                v = sv.visual_features(media.path, media.duration, token,
                                       lambda f: (mux.set("visual", f, "Analisando as imagens (movimento, flashes, cortes)…"), pace()),
                                       strip_dir=strip, strip_step=2.0 if media.duration <= 3600 else 4.0,
                                       hwaccel=self.profile.decode_hwaccel)
            if want_visual and v is not None and self.ai.scene_detector_enabled and "scene_detector_applied" not in v.arrays:
                try:
                    from analysis.scenes import detect_scene_cuts
                    mux.set("visual", 0.92, "Detectando cortes com PySceneDetect AdaptiveDetector…")
                    cuts = detect_scene_cuts(media.path, adaptive_threshold=3.0, min_scene_len=12, frame_skip=1)
                    if cuts:
                        v.cuts = np.unique(np.concatenate([np.asarray(v.cuts, dtype=np.float32),
                                                           np.asarray(cuts, dtype=np.float32)]))
                    v.arrays["scene_detector_applied"] = np.asarray([1], dtype=np.uint8)
                    feature_dirty["v"] = True
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"PySceneDetect não aplicado ({exc}); mantive os cortes visuais tradicionais.")
            mux.set("visual", 1.0)
            timings["visual"] = time.time() - t0

        try:
            with ThreadPoolExecutor(max_workers=2 if want_visual else 1) as ex:
                futs = [ex.submit(audio_branch)] + ([ex.submit(visual_branch)] if want_visual else [])
                try:
                    for f in futs:
                        f.result()
                except BaseException:
                    token.cancel()
                    raise
            if (not cached["features"] or feature_dirty["v"]) and (a is not None or v is not None):
                self._save_features(media, a, v)
            token.check()

            # ---- fala
            t0 = time.time()
            sp = self._speech(media, a, wav, token, mux, warnings, cached, use_cache)
            timings["speech"] = time.time() - t0
            # ---- fusão
            t0 = time.time()
            mux.set("fuse", 0.2, "Identificando momentos interessantes…")
            res = analyze_moments(media.id, media.duration, a, v, sp, opts)
            warnings += res.warnings
            timings["fusion"] = time.time() - t0
            mux.set("fuse", 1.0)
            object_info: dict = {}
            if want_visual and self.object_refiner is not None:
                mux.set("objects", 0.02, "Rastreando aviões e veículos com YOLO11x + ByteTrack…")
                try:
                    ost = self.object_refiner.refine(media, res.moments, self.cache, token,
                                                     lambda f: mux.set("objects", f, "YOLO11x + ByteTrack: rastreando objetos…"))
                    object_info = {"asked": ost.asked, "tracked": ost.tracked, "failed": ost.failed,
                                   "skipped": ost.skipped_reason}
                    if ost.skipped_reason:
                        warnings.append(f"Rastreamento YOLO não aplicado: {ost.skipped_reason}")
                except Cancelled:
                    raise
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"YOLO11x falhou ({exc}); mantive a análise visual original.")
            mux.set("objects", 1.0)
            # ---- contexto (IA local)
            llm_info: dict = {"objects": object_info} if object_info else {}
            if use_llm and self.refiner is not None and self.ai.use_ollama:
                mux.set("llm", 0.05, "Entendendo o contexto com a IA local…")
                try:
                    st = self.refiner.refine(res.moments, token, lambda f: mux.set("llm", f))
                    llm_info.update({"asked": st.asked, "changed": st.changed, "failed": st.failed, "skipped": st.skipped_reason})
                    if st.skipped_reason:
                        warnings.append(f"Contexto por IA local não aplicado: {st.skipped_reason}")
                except Cancelled:
                    raise
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"Contexto por IA local falhou ({exc}); seguindo só com os detectores.")
            mux.set("llm", 1.0)
            if use_llm and self.vision_refiner is not None and want_visual:
                mux.set("vision", 0.02, "Revisando momentos ambíguos com IA visual local…")
                try:
                    vst = self.vision_refiner.refine(media, res.moments, self.cache, token,
                                                     lambda f: mux.set("vision", f, "Revisando quadros com Qwen3-VL…"))
                    llm_info["vision"] = {"asked": vst.asked, "changed": vst.changed, "failed": vst.failed,
                                          "thinking_asked": vst.thinking_asked, "thinking_used": vst.thinking_used,
                                          "skipped": vst.skipped_reason}
                    if vst.skipped_reason:
                        warnings.append(f"Revisão visual não aplicada: {vst.skipped_reason}")
                except Cancelled:
                    raise
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"Revisão visual local falhou ({exc}); mantive a análise original.")
            mux.set("vision", 1.0)
            if progress:
                progress(1.0, "Análise concluída")
            return AnalysisReport(media.id, res, sp, warnings, timings, cached, llm_info)
        finally:
            for p in tmpdir.glob("*"):
                p.unlink(missing_ok=True)
            try:
                tmpdir.rmdir()
            except OSError:
                pass

    def _speech(self, media, a, wav, token, mux, warnings, cached, use_cache) -> SpeechResult:
        if not media.has_audio:
            mux.set("speech", 1.0)
            return SpeechResult([], "none")
        backend = self._backend or FasterWhisperBackend(self.profile.whisper_model, self.profile.whisper_device, self.profile.whisper_compute,
                                                        self.ai.whisper_language, (self.models_dir / "whisper") if self.models_dir else None, self.gate)
        if self.ai.whisper_enabled:
            if use_cache:
                hit = self._load_speech(media, getattr(backend, "model_name", ""))
                if hit is not None:
                    cached["speech"] = True
                    mux.set("speech", 1.0, "Usando transcrição guardada…")
                    return hit
            ok, why = backend.available()
            if ok and not wav.exists():                      # características vieram do cache: extrai o áudio só para transcrever
                mux.set("speech", 0.01, "Extraindo o áudio…")
                if not sa.decode_audio_16k(media.path, wav, token):
                    ok, why = False, "Não consegui extrair o áudio para transcrever."
                    warnings.append(why + " Usei a detecção de fala por energia.")
                    ok = False
                    why = ""
            if ok:
                try:
                    mux.set("speech", 0.02, f"Transcrevendo as falas ({getattr(backend, 'model_name', 'whisper')})…")
                    audio = sa.load_wav16k(wav)
                    segs = backend.transcribe(audio, media.duration, token, lambda f: mux.set("speech", f, "Transcrevendo as falas…"))
                    sp = SpeechResult(segs, "whisper", getattr(backend, "model_name", ""))
                    self._save_speech(media, sp)
                    mux.set("speech", 1.0)
                    return sp
                except Cancelled:
                    raise
                except Exception as exc:  # noqa: BLE001
                    log.warning("Whisper falhou: %s", exc)
                    warnings.append(f"A transcrição falhou ({exc}). Usei a detecção de fala por energia (sem texto).")
            elif why:
                warnings.append(f"{why} Usei a detecção de fala por energia (sem texto); ação e eventos continuam funcionando.")
        # ---- VAD local: separa fala de música/ruído quando Whisper não está disponível
        if self.vad_backend is not None:
            if use_cache:
                hit = self._load_speech(media, "silero-vad")
                if hit is not None:
                    cached["speech"] = True
                    mux.set("speech", 1.0, "Usando segmentos Silero VAD guardados…")
                    return hit
            vad_ok, vad_why = self.vad_backend.available()
            if vad_ok:
                if not wav.exists():
                    mux.set("speech", 0.01, "Extraindo áudio para Silero VAD…")
                    if not sa.decode_audio_16k(media.path, wav, token):
                        vad_ok = False
                        vad_why = "Não consegui extrair áudio para Silero VAD."
                if vad_ok and wav.exists():
                    try:
                        mux.set("speech", 0.05, "Separando fala com Silero VAD…")
                        vad_segments = self.vad_backend.detect(wav, media.duration, token)
                        sp = SpeechResult(vad_segments, "silero-vad", "silero-vad")
                        self._save_speech(media, sp)
                        mux.set("speech", 1.0, "Fala segmentada com Silero VAD.")
                        return sp
                    except Cancelled:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        warnings.append(f"Silero VAD falhou ({exc}); usei a detecção por energia.")
            else:
                warnings.append(f"Silero VAD indisponível: {vad_why}; usei a detecção por energia.")
        # ---- substituto final: fala por energia (sem transcrição)
        segs: list[SpeechSegment] = []
        if a is not None:
            segs = energy_segments(speech_intervals(audio_events(a)["speech"], sa.BIN))
        mux.set("speech", 1.0)
        return SpeechResult(segs, "energy" if segs else "none")
