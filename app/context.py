"""CONTEXTO DA APLICAÇÃO — liga todos os módulos (sem Qt). A interface só chama estes métodos e mostra o resultado.

Regra de threads: métodos `*_worker` rodam em segundo plano e só CALCULAM (nunca mexem no projeto);
os métodos `apply_*` e as edições do modelo rodam na thread da interface.
"""
from __future__ import annotations

import logging
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ai.boundaries import BoundaryRefiner
from ai.catalog import catalog, disk_free_gb
from ai.context import ContextRefiner
from ai.montage import MontageOptions, MontagePlan, plan_montage
from ai.ollama import OllamaClient
from ai.vision import VisionRefiner
from ai.beats import BEATsBackend
from analysis.vad import SileroVADBackend
from analysis.objects import YoloObjectRefiner
from analysis.moments import AnalysisOptions
from analysis.pipeline import AnalysisPipeline, AnalysisReport
from analysis.speech import whisper_installed
from app import paths
from app.errors import AppError
from app.settings import Settings, get_settings
from app.tasks import CancelToken, TaskInfo, TaskManager
from app.version import APP_NAME, __version__
from cache.manager import CacheManager
from editor.assemble import apply_plan, pinned_segments, split_pinned
from editor.model import MediaRef, Moment, Project, ProjectSettings
from editor.ops import Editor
from hardware.detect import HardwareInfo, detect_hardware
from hardware.gpu_gate import GpuGate
from hardware.monitor import SystemMonitor
from hardware.tuning import Governor, Profile, build_profile
from history.store import UsageHistory
from media import ffmpeg_tools as ff
from media.importer import ImportResult, collect_files, import_files
from media.pcm import PcmCache
from media.proxy import make_proxy, needs_proxy, proxy_for
from media.thumbnails import make_strip, make_thumbnail
from media.waveform import WaveformStore
from projects.autosave import AutoSaver
from projects.persistence import ProjectIO, RecentProjects
from render.encoders import RESOLUTIONS, EncodeSettings
from render.exporter import ExportResult, Exporter

log = logging.getLogger("aae.ctx")


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    fix: str = ""
    critical: bool = False


class AppContext:
    def __init__(self, settings: Settings | None = None, start_monitor: bool = False) -> None:
        self.settings = settings or get_settings()
        self.cache = CacheManager(max_gb=self.settings.cache.max_gb)
        self.cache.cleanup_tmp()
        self.hw: HardwareInfo = detect_hardware()
        self.profile: Profile = build_profile(self.hw, self.settings)
        self.monitor = SystemMonitor(enable_gpu=self.hw.gpu.present)
        if start_monitor:
            self.monitor.start()
        self.governor = Governor(self.monitor, self.profile)
        self.gate = GpuGate()
        self.beats = BEATsBackend(gate=self.gate) if self.settings.ai.beats_enabled else None
        self.vad = SileroVADBackend() if self.settings.ai.silero_vad_enabled else None
        self.yolo = YoloObjectRefiner(gate=self.gate) if self.settings.ai.yolo_enabled else None
        self.tasks = TaskManager(max_workers=3)
        self.history = UsageHistory()
        self.io = ProjectIO(keep_backups=self.settings.autosave.keep_backups)
        self.autosaver = AutoSaver(self.io, self.settings.autosave.interval_s, enabled=self.settings.autosave.enabled)
        self.recents = RecentProjects()
        self.waveforms = WaveformStore(self.cache)
        self.pcm = PcmCache(self.cache, 48000)
        self.ollama = OllamaClient(self.settings.ai.ollama_url, self.settings.ai.ollama_model)
        self.ollama_vision = OllamaClient(self.settings.ai.ollama_url, self.settings.ai.ollama_vision_model) if self.settings.ai.ollama_vision_model else None
        self.ollama_thinking = OllamaClient(self.settings.ai.ollama_url, self.settings.ai.ollama_thinking_model) if self.settings.ai.ollama_thinking_model else None
        # Registra os descarregadores já na inicialização: exportar sem ter analisado
        # nesta sessão também precisa liberar modelos Ollama que estejam ocupando VRAM.
        self._register_ollama_unloaders()
        self.project: Project = Project("Novo projeto")
        self.editor = Editor(self.project, self.settings.audio.music_default_db)
        self._project_listeners: list[Callable[[Project], None]] = []

    # ================================================================== projeto
    def on_project_replaced(self, fn: Callable[[Project], None]) -> None:
        self._project_listeners.append(fn)

    def set_project(self, p: Project) -> None:
        self.project = p
        self.editor = Editor(p, self.settings.audio.music_default_db)
        for fn in list(self._project_listeners):
            fn(p)

    def new_project(self, name: str = "Novo projeto", settings: ProjectSettings | None = None) -> Project:
        p = Project(name, settings)
        self.io.save(p)                                           # nasce no disco: autosave protege desde o primeiro segundo
        self.set_project(p)
        self.recents.touch(p)
        return p

    def open_project(self, path: str | Path) -> tuple[Project, str]:
        p, warn = self.io.load(path)
        missing = [m.name for m in p.media.values() if not Path(m.path).exists()]
        if missing:
            warn = (warn + "\n" if warn else "") + f"{len(missing)} arquivo(s) de mídia não foram encontrados (movidos ou apagados): " + ", ".join(missing[:4]) + ("…" if len(missing) > 4 else "")
        self.set_project(p)
        self.recents.touch(p)
        return p, warn

    def save_project(self, path: str | Path | None = None) -> Path:
        out = self.io.save(self.project, path, backup=True)
        self.recents.touch(self.project)
        return out

    def autosave_tick(self) -> bool:
        return self.autosaver.tick(self.project)

    def adopt_project_settings_from(self, media: MediaRef) -> None:
        """Primeiro vídeo do projeto define o FPS (e a proporção) padrão: evita converter 30 fps em 60 sem necessidade."""
        p = self.project
        if p.media and sum(1 for m in p.media.values() if m.kind == "video") > 1:
            return
        if media.kind != "video" or media.fps <= 0:
            return
        num, den = ProjectSettings.fps_to_ratio(media.fps)
        std = {(24, 1), (25, 1), (30, 1), (50, 1), (60, 1), (24000, 1001), (30000, 1001), (60000, 1001)}
        if (num, den) not in std:
            num, den = (60, 1) if media.fps > 45 else (30, 1)
        if media.width and media.height and media.width / media.height < 1.2:        # vertical/quadrado: tela do projeto acompanha
            w, h = (1080, 1920) if media.height > media.width else (1080, 1080)
        else:
            w, h = 1920, 1080
        if not p.clips:
            with p.silent():
                p.settings.fps_num, p.settings.fps_den, p.settings.width, p.settings.height = num, den, w, h

    # ================================================================== mídia
    def import_worker(self, items: list[str | Path], token: CancelToken, progress: Callable[[float, str], None]) -> ImportResult:
        files = collect_files(items)
        if not files:
            raise AppError("Não encontrei arquivos de mídia nessa seleção.")
        return import_files(files, lambda fp: self.project.find_media_by_fingerprint(fp), token, progress, workers=self.profile.analysis_workers + 2)

    def apply_import(self, res: ImportResult) -> list[MediaRef]:
        with self.project.silent():
            for m in res.added:
                self.project.add_media(m)
        for m in res.added[:1]:
            self.adopt_project_settings_from(m)
        return res.all_usable

    def prepare_media_worker(self, media: MediaRef, token: CancelToken, progress: Callable[[float, str], None]) -> dict:
        """Miniatura, waveform, faixa de quadros, proxy (se precisar) e cache PCM — em prioridade baixa, nunca bloqueia a edição."""
        out: dict = {"id": media.id}
        steps = 5
        k = 0

        def step(msg):
            nonlocal k
            progress(k / steps, msg)
            k += 1

        step("Miniatura…")
        out["thumb"] = str(make_thumbnail(media, self.cache, 320, token) or "")
        if media.has_audio:
            step("Forma de onda…")
            self.waveforms.ensure(media, token)
            step("Áudio original (cache)…")
            self.pcm.ensure(media, token)
        k = 3
        if media.kind == "video":
            step("Quadros da timeline…")
            make_strip(media, self.cache, token)
            if needs_proxy(media, self.settings.proxy):
                step("Proxy de prévia…")
                out["proxy"] = str(make_proxy(media, self.cache, self.settings.proxy.height, token, None, self.profile.use_nvenc) or "")
        progress(1.0, "Pronto")
        return out

    def apply_prepared(self, info: dict) -> None:
        m = self.project.media.get(info.get("id", ""))
        if not m:
            return
        with self.project.silent():
            if info.get("thumb"):
                self.project.update_media(m.id, thumb_path=info["thumb"])
            if info.get("proxy"):
                self.project.update_media(m.id, proxy_path=info["proxy"])

    # ================================================================== análise
    def make_pipeline(self, with_llm: bool = True) -> AnalysisPipeline:
        refiner = ContextRefiner(self.ollama, gate=self.gate) if (with_llm and self.settings.ai.use_ollama) else None
        vision = VisionRefiner(self.ollama_vision, gate=self.gate, thinking_client=self.ollama_thinking) if (with_llm and self.settings.ai.use_ollama and self.ollama_vision) else None
        return AnalysisPipeline(self.cache, self.profile, self.settings.ai, self.governor, self.gate, None, refiner,
                                paths.models_dir(), vision_refiner=vision, beats_backend=self.beats, vad_backend=self.vad, object_refiner=self.yolo)

    def analysis_options(self) -> AnalysisOptions:
        a = self.settings.ai
        return AnalysisOptions(sensitivity=a.action_sensitivity, focus=a.focus)

    def analyze_worker(self, media: MediaRef, token: CancelToken, progress: Callable[[float, str], None],
                       use_cache: bool = True, opts: AnalysisOptions | None = None) -> AnalysisReport:
        return self.make_pipeline().run(media, opts or self.analysis_options(), token, progress, use_cache=use_cache)

    def apply_analysis(self, media_id: str, report: AnalysisReport) -> None:
        p = self.project
        with p.silent():
            p.set_moments_for_media(media_id, report.moments)
            an = dict(p.analyses)
            an[media_id] = {"stats": report.result.stats, "warnings": report.warnings, "speech": report.speech.source,
                            "whisper_model": report.speech.model, "when": time.time(), "timings": report.timings, "llm": report.llm}
            p.set_meta(analyses=an)

    # ================================================================== montagem
    def montage_options(self, mode: str = "initial", seed: int | None = None, allow_reuse: bool = False,
                        target: float | None = None) -> MontageOptions:
        m = self.settings.montage
        return MontageOptions(target_seconds=target or m.target_seconds, style=m.style, order=m.order, focus=self.settings.ai.focus,
                              avoid_used=m.avoid_used, allow_reuse=allow_reuse or m.allow_reuse_if_short,
                              avoid_session_repeats=m.avoid_session_repeats, min_clip=m.min_clip_seconds, max_clip=m.max_clip_seconds,
                              min_score=m.min_score, tolerance=m.overlap_tolerance_s, overlap_ratio=m.overlap_ratio,
                              seed=self.project.montage.generation if seed is None else seed, mode=mode)

    def plan_worker(self, opts: MontageOptions) -> MontagePlan:
        """Pode rodar em segundo plano: só LÊ o projeto (copie antes se houver edição concorrente)."""
        p = self.project
        moments = list(p.moments.values())
        speech = {}
        act = {}
        durations = {m.id: m.duration for m in p.media.values()}
        pipe = None
        for mid in {m.media_id for m in moments}:
            med = p.media.get(mid)
            if not med:
                continue
            try:
                import numpy as np
                from analysis.signals_audio import AudioFeatures
                pipe = pipe or self.make_pipeline(with_llm=False)
                a, v = pipe._load_features(med)
                if a is not None or v is not None:
                    from analysis.moments import build_tracks
                    act[mid] = build_tracks(a, v, med.duration).act
                sp = pipe._load_speech(med, "")
                if sp:
                    speech[mid] = sp
            except Exception:
                log.debug("sem curvas em cache para %s", mid, exc_info=True)
        refiner = BoundaryRefiner(speech, act, durations)
        order = [m.id for m in sorted(p.media.values(), key=lambda m: m.added)]
        dropped: list[str] = []
        if opts.avoid_used and not opts.allow_reuse:
            pinned, dropped = split_pinned(p, self.history.used_intervals, opts.tolerance, opts.overlap_ratio)
        else:
            pinned = pinned_segments(p)
        plan = plan_montage(moments, dict(p.media), self.history.used_intervals, opts, session_seen=list(p.montage.seen),
                            pinned=pinned, media_order=order, boundary_fn=refiner)
        plan.dropped_clip_ids = dropped
        if dropped:
            plan.notes.append(f"{len(dropped)} clipe(s) fixado(s) por você já foram usados em vídeo exportado e saíram desta montagem "
                              "(para reutilizá-los, permita a reutilização ou insira-os de novo à mão).")
        return plan

    def apply_montage(self, plan: MontagePlan, label: str | None = None) -> list[str]:
        label = label or ("Gerar novas partes inéditas" if plan.mode == "new_parts" else "Gerar montagem com IA")
        return apply_plan(self.project, self.editor, plan, label)

    def inventory(self) -> dict:
        """Indicadores de 'partes inéditas' por vídeo: quanto já foi usado em exportações e quanto ainda é inédito."""
        out = {}
        for m in self.project.media.values():
            if m.kind == "video" and m.fingerprint:
                out[m.id] = self.history.availability(m.fingerprint, m.duration, self.settings.montage.overlap_tolerance_s)
        return out

    # ================================================================== exportação
    def encode_settings(self, preset: str | None = None, **over) -> EncodeSettings:
        ex = self.settings.export
        ps = self.project.settings
        preset = preset or ex.preset
        w, h = RESOLUTIONS.get(preset, (ps.width, ps.height))
        fps_num, fps_den = (ps.fps_num, ps.fps_den) if not ex.fps else ProjectSettings.fps_to_ratio(ex.fps)
        es = EncodeSettings(width=w, height=h, fps_num=fps_num, fps_den=fps_den, codec=ex.codec, encoder=ex.encoder, quality=ex.quality,
                            container=ex.container, audio_kbps=self.settings.audio.export_audio_kbps)
        for k, v in over.items():
            setattr(es, k, v)
        return es

    def snapshot(self) -> Project:
        """Retrato independente do projeto (chamar na thread da interface). Tarefas longas trabalham nele: editar durante a
        exportação/medição não as afeta nem as corrompe."""
        snap = Project.from_dict(self.project.to_dict())
        snap.path = ""
        return snap

    def export_worker(self, out_path: str | Path, es: EncodeSettings, token: CancelToken,
                      progress: Callable[[float, str], None], project: Project | None = None) -> ExportResult:
        ex = Exporter(project or self.project, self.cache, self.settings, self.hw, self.profile, self.pcm, self.history, gate=self.gate)
        return ex.export(out_path, es, token, progress)

    def export_job(self, out_path: str | Path, es: EncodeSettings) -> Callable[[CancelToken, Callable[[float, str], None]], ExportResult]:
        snap = self.snapshot()                                   # tirado AGORA, na thread da interface
        return lambda token, progress: self.export_worker(out_path, es, token, progress, snap)

    def default_export_path(self) -> Path:
        base = Path(self.settings.export.out_dir) if self.settings.export.out_dir else paths.exports_dir()
        base.mkdir(parents=True, exist_ok=True)
        stem = (self.project.name or "video").replace(" ", "_")
        n = 1
        while (base / f"{stem}_{n:02d}.{self.settings.export.container}").exists():
            n += 1
        return base / f"{stem}_{n:02d}.{self.settings.export.container}"

    # ================================================================== requisitos e modelos
    def system_check(self) -> list[Check]:
        out: list[Check] = []
        try:
            out.append(Check("FFmpeg", True, f"versão {ff.ffmpeg_version()} ({ff.find_tool('ffmpeg')})"))
            enc = ff.list_encoders()
            out.append(Check("Codificador H.264 (CPU)", "libx264" in enc, "libx264 disponível" if "libx264" in enc else "libx264 ausente",
                             "Use um FFmpeg com libx264.", critical="libx264" not in enc))
        except AppError as exc:
            out.append(Check("FFmpeg", False, exc.message, "Reinstale o aplicativo (o instalador inclui o FFmpeg).", True))
        g = self.hw.gpu
        out.append(Check("GPU NVIDIA", g.present, f"{g.name} · {g.vram_total_gb:.0f} GB VRAM · driver {g.driver}" if g.present else "não detectada (tudo roda na CPU)",
                         "Instale o driver NVIDIA mais recente para usar NVENC e a IA na GPU."))
        out.append(Check("NVENC (exportação por GPU)", self.hw.nvenc_h264, "H.264 testado e funcionando" if self.hw.nvenc_h264 else "indisponível: a exportação usará a CPU",
                         "Atualize o driver NVIDIA."))
        out.append(Check("Faster-Whisper (transcrição)", whisper_installed(), "instalado" if whisper_installed() else "não instalado: usarei fala por energia (sem texto)",
                         "Instale com: pip install faster-whisper"))
        up = self.ollama.available()
        out.append(Check("Ollama (IA de contexto)", up, f"rodando · modelo {self.settings.ai.ollama_model} {'instalado' if self.ollama.has_model() else 'NÃO instalado'}" if up else "não está rodando (opcional)",
                         "Instale o Ollama e rode: ollama pull qwen2.5:7b"))
        if self.settings.ai.ollama_vision_model:
            vision_ok = up and self.ollama.has_model(self.settings.ai.ollama_vision_model)
            out.append(Check("Qwen3-VL (revisão visual)", vision_ok,
                             "modelo visual instalado" if vision_ok else f"modelo visual não instalado: {self.settings.ai.ollama_vision_model}",
                             f"Na aba Modelos, baixe {self.settings.ai.ollama_vision_model}."))
        if self.settings.ai.ollama_thinking_model:
            thinking_ok = up and self.ollama.has_model(self.settings.ai.ollama_thinking_model)
            out.append(Check("Qwen3-VL Thinking (segunda opinião)", thinking_ok,
                             "modelo Thinking instalado" if thinking_ok else f"modelo Thinking não instalado: {self.settings.ai.ollama_thinking_model}",
                             f"Na aba Modelos, baixe {self.settings.ai.ollama_thinking_model}."))
        if self.settings.ai.beats_enabled:
            beats_ok, beats_detail = self.beats.available() if self.beats is not None else (False, "BEATs desativado.")
            out.append(Check("BEATs iter3+ AS2M", beats_ok, beats_detail,
                             "Na aba Modelos, baixe BEATs e instale as dependências em INSTALAR_IA_GPU.bat."))
        if self.settings.ai.silero_vad_enabled:
            vad_ok, vad_detail = self.vad.available() if self.vad is not None else (False, "Silero VAD desativado.")
            out.append(Check("Silero VAD", vad_ok, vad_detail,
                             "Execute INSTALAR_IA_GPU.bat para instalar Silero VAD e PyTorch."))
        if self.settings.ai.scene_detector_enabled:
            from analysis.scenes import available as scene_available
            scene_ok, scene_detail = scene_available()
            out.append(Check("PySceneDetect AdaptiveDetector", scene_ok, scene_detail,
                             "Execute INSTALAR_IA_GPU.bat para instalar PySceneDetect."))
        if self.settings.ai.yolo_enabled:
            yolo_ok, yolo_detail = self.yolo.available() if self.yolo is not None else (False, "YOLO desativado.")
            out.append(Check("YOLO11x + ByteTrack", yolo_ok, yolo_detail,
                             "Na aba Modelos, baixe YOLO11x e instale as dependências de IA GPU."))
        free = disk_free_gb()
        out.append(Check("Espaço em disco", free > 20, f"{free:.0f} GB livres", "Libere espaço: o cache e as exportações usam bastante.", free < 5))
        out.append(Check("RAM", self.hw.ram_total_gb >= 8, f"{self.hw.ram_total_gb:.0f} GB"))
        return out

    def models(self) -> list:
        return catalog(self.hw, self.profile.max_vram_gb, self.ollama)

    def refresh_profile(self) -> None:
        # Libera modelos da configuração anterior antes de recriar os clientes.
        for client in (getattr(self, "ollama", None), getattr(self, "ollama_vision", None),
                       getattr(self, "ollama_thinking", None)):
            if client is not None:
                client.unload()
        old_beats = getattr(self, "beats", None)
        if old_beats is not None:
            old_beats.unload()
        old_vad = getattr(self, "vad", None)
        if old_vad is not None:
            old_vad.unload()
        old_yolo = getattr(self, "yolo", None)
        if old_yolo is not None:
            old_yolo.unload()
        self.profile = build_profile(self.hw, self.settings)
        self.governor.profile = self.profile
        self.autosaver.configure(self.settings.autosave.interval_s, self.settings.autosave.enabled)
        self.ollama = OllamaClient(self.settings.ai.ollama_url, self.settings.ai.ollama_model)
        self.ollama_vision = OllamaClient(self.settings.ai.ollama_url, self.settings.ai.ollama_vision_model) if self.settings.ai.ollama_vision_model else None
        self.ollama_thinking = OllamaClient(self.settings.ai.ollama_url, self.settings.ai.ollama_thinking_model) if self.settings.ai.ollama_thinking_model else None
        self._register_ollama_unloaders()
        self.beats = BEATsBackend(gate=self.gate) if self.settings.ai.beats_enabled else None
        self.vad = SileroVADBackend() if self.settings.ai.silero_vad_enabled else None
        self.yolo = YoloObjectRefiner(gate=self.gate) if self.settings.ai.yolo_enabled else None

    def _register_ollama_unloaders(self) -> None:
        """Mantém todos os modelos Ollama registrados mesmo antes da primeira análise."""
        self.gate.register_unloader("ollama", self.ollama.unload)
        if self.ollama_vision is not None:
            self.gate.register_unloader("ollama_vision", self.ollama_vision.unload)
        if self.ollama_thinking is not None:
            self.gate.register_unloader("ollama_thinking", self.ollama_thinking.unload)

    # ================================================================== encerramento
    def shutdown(self) -> None:
        try:
            self.tasks.shutdown(wait=False)
            self.monitor.stop()
            if self.project.path:
                self.io.save(self.project, backup=True)
            self.io.shutdown()
            self.history.close()
            self.pcm.close()
        except Exception:
            log.exception("erro ao encerrar")
