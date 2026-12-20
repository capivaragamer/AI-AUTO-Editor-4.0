"""EXPORTAÇÃO PROFISSIONAL.

Lê o MODELO (o mesmo da timeline/prévia) e produz o arquivo final:
  1. preflight: projeto consistente, arquivos presentes, espaço em disco;
  2. áudio: cache PCM do original + mixagem sem filtros (audio/mixer.py) -> WAV float;
  3. vídeo: partes de ~20 s (NVENC se funcionar de verdade; senão CPU), com cache por parte e cancelamento real;
  4. união das partes SEM recodificar + áudio AAC;
  5. VALIDAÇÃO do arquivo (quadros, duração, resolução, áudio, decodifica início e fim);
  6. só então: conclui, grava no histórico de partes usadas e no registro do projeto.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from app.errors import ExportError
from app.settings import Settings
from app.tasks import CancelToken, Cancelled
from audio.mixer import AudioMixer, MixReport, audible_clips
from cache.manager import CacheManager
from editor.assemble import used_segments_for_history
from editor.model import Project
from hardware.detect import HardwareInfo
from hardware.tuning import Profile
from history.store import UsageHistory
from media import ffmpeg_tools as ff
from media.pcm import PcmCache
from render.encoders import EncodeSettings, ResolvedEncoder, resolve_encoder, video_args
from render.graph import ChunkPlan, GraphBuilder
from render.validate import Validation, validate_output

log = logging.getLogger("aae.export")
Progress = Callable[[float, str], None]


@dataclass
class ExportResult:
    path: Path
    duration: float
    frames: int
    size: int
    encoder: str
    gpu: bool
    elapsed: float
    chunks: int
    chunks_reused: int
    warnings: list[str] = field(default_factory=list)
    validation: Validation | None = None
    history_id: int | None = None
    audio: MixReport | None = None
    log_entry: dict = field(default_factory=dict)


_slash_ok: bool | None = None


def filter_flag() -> str:
    """FFmpeg 7+ prefere `-/filter_complex arquivo`; versões antigas usam `-filter_complex_script`. Testa de verdade uma vez."""
    global _slash_ok
    if _slash_ok is None:
        import tempfile
        fd, name = tempfile.mkstemp(suffix=".txt")
        os.close(fd)  # Windows não permite apagar o arquivo enquanto o handle do mkstemp está aberto.
        f = Path(name)
        try:
            f.write_text("color=c=black:s=64x64:d=0.1[v]", encoding="utf-8")
            r = ff.run(["ffmpeg", "-v", "error", "-nostdin", "-/filter_complex", str(f), "-map", "[v]", "-f", "null", "-"], timeout=20, check=False)
            _slash_ok = r.returncode == 0
        except Exception:
            _slash_ok = False
        finally:
            f.unlink(missing_ok=True)
    return "-/filter_complex" if _slash_ok else "-filter_complex_script"


class Exporter:
    def __init__(self, project: Project, cache: CacheManager, cfg: Settings, hw: HardwareInfo, profile: Profile,
                 pcm: PcmCache, history: UsageHistory | None = None, gate=None) -> None:
        self.p, self.cache, self.cfg, self.hw, self.profile, self.pcm, self.history = project, cache, cfg, hw, profile, pcm, history
        self.gate = gate

    # ------------------------------------------------------------------ preparação
    def preflight(self, out_path: Path, es: EncodeSettings) -> list[str]:
        p = self.p
        if p.video_end_time() <= 0:
            raise ExportError("A timeline está vazia: não há nada para exportar.")
        bad = p.validate()
        if bad:
            raise ExportError("O projeto tem inconsistências internas e não pode ser exportado.", "\n".join(bad[:10]))
        missing = sorted({m.path for c in p.clips.values() if c.media_id and (m := p.media.get(c.media_id)) and not Path(m.path).exists()})
        if missing:
            raise ExportError("Alguns arquivos de mídia usados na timeline não foram encontrados:\n" + "\n".join(missing[:8])
                              + ("\n…" if len(missing) > 8 else ""))
        out_dir = out_path.parent
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            probe = out_dir / ".aae_write_test"
            probe.write_text("x")
            probe.unlink()
        except OSError as exc:
            raise ExportError(f"Não consigo gravar na pasta de destino:\n{out_dir}", str(exc)) from exc
        warnings: list[str] = []
        dur = p.video_end_time()
        est = int(dur * (30e6 if es.quality == "max" else 15e6) / 8 * 2.2)        # chunks + arquivo final, estimativa folgada
        free = shutil.disk_usage(out_dir).free
        if free < est:
            raise ExportError(f"Espaço insuficiente em disco: preciso de ~{est / 2**30:.1f} GB e há {free / 2**30:.1f} GB livres em {out_dir}.")
        if any(m.hdr for m in p.media.values() if m.kind == "video"):
            warnings.append("Há vídeo HDR: ele será exportado como SDR, sem mapeamento de tons (as cores podem parecer lavadas).")
        if p.end_time() > dur + 0.05:
            warnings.append("Há música/áudio que passa do fim do vídeo: a parte excedente será cortada.")
        return warnings

    def _chunk_key(self, plan: ChunkPlan, enc: ResolvedEncoder, es: EncodeSettings, args: list[str]) -> str:
        files = []
        for spec in plan.inputs:
            try:
                st = os.stat(spec.path)
                files.append((spec.pre, spec.path, st.st_size, int(st.st_mtime)))
            except OSError:
                files.append((spec.pre, spec.path, 0, 0))
        blob = json.dumps([plan.filter_text, files, args, es.width, es.height, es.fps_str, plan.n_frames], ensure_ascii=False)
        return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:24]

    # ------------------------------------------------------------------ vídeo
    def _hd709(self, es: EncodeSettings) -> bool:
        vids = [m for m in self.p.media.values() if m.kind == "video" and any(c.media_id == m.id for c in self.p.clips.values())]
        return es.height >= 720 and all(m.height >= 720 for m in vids)

    def _render_chunk(self, plan: ChunkPlan, enc: ResolvedEncoder, es: EncodeSettings, work: Path, token: CancelToken,
                      on_progress: Callable[[float], None], reuse_ok: bool = True) -> tuple[Path, bool]:
        vargs = video_args(enc, es, threads=self.profile.ffmpeg_threads, tag_709=self._hd709(es))
        key = self._chunk_key(plan, enc, es, vargs)
        store = self.cache.dir("previews") / "chunks"
        store.mkdir(parents=True, exist_ok=True)
        out = store / f"{key}.mkv"
        if reuse_ok and out.exists() and out.stat().st_size > 0:
            on_progress(1.0)
            os.utime(out, None)
            return out, True
        script = work / f"graph_{plan.index:04d}.txt"
        script.write_text(plan.filter_text, encoding="utf-8")
        args: list[str] = ["-v", "error"]
        for spec in plan.inputs:
            args += [*spec.pre, "-i", spec.path]
        args += [filter_flag(), str(script), "-map", f"[{plan.out_label}]", "-an", "-frames:v", str(plan.n_frames), *vargs,
                 "-f", "matroska", str(out.with_suffix(".part"))]
        dur = plan.n_frames * es.fps_den / es.fps_num
        try:
            ff.run_with_progress(args, dur, token, on_progress, low_priority=self.profile.low_priority)
            out.with_suffix(".part").replace(out)
        finally:
            out.with_suffix(".part").unlink(missing_ok=True)
        return out, False

    def _render_all(self, plans: list[ChunkPlan], enc: ResolvedEncoder, es: EncodeSettings, work: Path, token: CancelToken,
                    report: Callable[[float, str], None], total_frames: int) -> tuple[list[Path], int]:
        fracs = [0.0] * len(plans)
        lock = __import__("threading").Lock()
        reused = 0

        def one(i: int):
            def cb(f: float) -> None:
                with lock:
                    fracs[i] = f
                    done = sum(fr * pl.n_frames for fr, pl in zip(fracs, plans)) / max(1, total_frames)
                report(done, f"Renderizando o vídeo ({enc.name})… parte {sum(1 for x in fracs if x >= 1.0)}/{len(plans)}")
            return self._render_chunk(plans[i], enc, es, work, token, cb)

        par = max(1, self.profile.export_parallel_chunks if enc.gpu else 1)
        outs: list[Path | None] = [None] * len(plans)
        if par == 1:
            for i in range(len(plans)):
                token.check()
                outs[i], r = one(i)
                reused += int(r)
        else:
            with ThreadPoolExecutor(max_workers=par) as ex:
                futs = [ex.submit(one, i) for i in range(len(plans))]
                try:
                    for i, f in enumerate(futs):
                        outs[i], r = f.result()
                        reused += int(r)
                except BaseException:
                    token.cancel()
                    raise
        return [o for o in outs if o is not None], reused

    # ------------------------------------------------------------------ principal
    def export(self, out_path: str | Path, es: EncodeSettings, token: CancelToken | None = None,
               progress: Progress | None = None, record_history: bool = True) -> ExportResult:
        token = token or CancelToken()
        out_path = Path(out_path)
        t_start = time.time()
        rep = lambda f, m: progress(min(0.999, max(0.0, f)), m) if progress else None
        warnings = self.preflight(out_path, es)
        enc = resolve_encoder(es, self.hw.nvenc_h264, self.hw.nvenc_hevc, ff.list_encoders())
        if enc.note:
            warnings.append(enc.note)
        p = self.p
        gb = GraphBuilder(p, self.cache, es.width, es.height, es.fps_num, es.fps_den, es.quality, hwaccel=self.profile.decode_hwaccel, hd709=self._hd709(es))
        total = gb.total_frames()
        duration = total * es.fps_den / es.fps_num
        spans = gb.plan_chunks(es.chunk_seconds)
        plans = [gb.chunk(i, a, b) for i, (a, b) in enumerate(spans)]
        work = self.cache.tmp_dir()
        part_out = out_path.with_name(out_path.stem + ".part" + out_path.suffix)
        repair_out = out_path.with_name(out_path.stem + ".repair" + out_path.suffix)
        mix_rep: MixReport | None = None
        gate_ctx = self.gate.use("nvenc") if self.gate else None
        if gate_ctx:
            gate_ctx.__enter__()
        try:
            # ---------------- áudio
            clips = audible_clips(p)
            has_audio = bool(clips)
            mix_wav = work / "mix.wav"
            if has_audio:
                medias = {c.media_id: p.media[c.media_id] for c in clips}
                n = len(medias)
                for k, m in enumerate(medias.values()):
                    token.check()
                    self.pcm.ensure(m, token, lambda f, k=k: rep(0.01 + 0.07 * (k + f) / n, f"Preparando o áudio original de {m.name}…"))
                mixer = AudioMixer(p, self.cfg.audio, workers=max(2, self.profile.analysis_workers + 1), pcm=self.pcm)
                mix_rep = mixer.render_to_file(mix_wav, "f32", 0.0, duration, token, lambda f, m: rep(0.08 + 0.07 * f, m))
                if mix_rep.skipped:
                    warnings.append(f"{len(mix_rep.skipped)} trecho(s) de áudio não puderam ser lidos e ficaram em silêncio.")
                if mix_rep.protection_applied:
                    warnings.append(f"O áudio passaria de 0 dBFS; apliquei proteção de picos (até -{mix_rep.max_reduction_db:.1f} dB, só nos picos).")
            else:
                warnings.append("O projeto não tem áudio audível: o arquivo foi gerado sem trilha de áudio.")
            token.check()

            # ---------------- vídeo
            vid_report = lambda f, m: rep(0.15 + 0.75 * f, m)
            reused = 0
            try:
                chunks, reused = self._render_all(plans, enc, es, work, token, vid_report, total)
            except Cancelled:
                raise
            except Exception as exc:  # noqa: BLE001
                if not enc.gpu:
                    raise
                log.warning("NVENC falhou (%s); refazendo com a CPU.", exc)
                warnings.append(f"A GPU (NVENC) falhou ({getattr(exc, 'detail', '') or exc}); exportei com a CPU.")
                enc = resolve_encoder(EncodeSettings(**{**es.__dict__, "encoder": "cpu"}), False, False, ff.list_encoders())
                chunks, reused = self._render_all(plans, enc, es, work, token, vid_report, total)
            token.check()

            # ---------------- união + áudio
            rep(0.91, "Unindo as partes e codificando o áudio…")
            lst = work / "list.txt"
            lst.write_text("".join("file '" + str(c).replace("\\", "/").replace("'", "'\\''") + "'\n" for c in chunks), encoding="utf-8")
            cmd = ["-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst)]
            if has_audio:
                cmd += ["-i", str(mix_wav)]
            cmd += ["-map", "0:v:0"] + (["-map", "1:a:0", "-c:a", "aac", "-b:a", f"{es.audio_kbps}k", "-ar", str(p.settings.sample_rate)] if has_audio else [])
            cmd += ["-c:v", "copy", "-t", f"{duration:.6f}"]
            if enc.name in ("libx265", "hevc_nvenc") and es.container in ("mp4", "mov"):
                cmd += ["-tag:v", "hvc1"]
            fmt = {"mp4": "mp4", "mov": "mov", "mkv": "matroska"}.get(es.container, "mp4")
            if fmt == "mp4":
                cmd += ["-movflags", "+faststart"]
            cmd += ["-f", fmt, str(part_out)]
            ff.run_with_progress(cmd, duration, token, lambda f: rep(0.91 + 0.05 * f, "Unindo as partes e codificando o áudio…"))
            token.check()

            # ---------------- validação
            rep(0.97, "Verificando o arquivo final…")
            codec = {"libx264": "h264", "h264_nvenc": "h264", "libx265": "hevc", "hevc_nvenc": "hevc"}[enc.name]
            val = validate_output(part_out, duration=duration, width=gb.W, height=gb.H, fps=es.fps, frames=total, has_audio=has_audio, codec=codec)
            cadence_only = bool(val.problems) and all(p.startswith("Cadência irregular") for p in val.problems)
            if not val.ok and cadence_only:
                # A concatenação por cópia pode preservar uma descontinuidade de PTS
                # entre partes. Reencoda só neste caso, normalizando a cadência CFR.
                repair_out.unlink(missing_ok=True)

                def repair_with(encoder: ResolvedEncoder) -> None:
                    args = ["-v", "error", "-nostdin", "-y", "-i", str(part_out), "-map", "0:v:0",
                            "-vf", f"fps={es.fps_str}", "-fps_mode", "cfr", "-frames:v", str(total),
                            *video_args(encoder, es, threads=self.profile.ffmpeg_threads, tag_709=self._hd709(es))]
                    if has_audio:
                        args += ["-map", "0:a:0", "-c:a", "copy"]
                    args += ["-t", f"{duration:.6f}"]
                    if encoder.name in ("libx265", "hevc_nvenc") and es.container in ("mp4", "mov"):
                        args += ["-tag:v", "hvc1"]
                    if fmt == "mp4":
                        args += ["-movflags", "+faststart"]
                    args += ["-f", fmt, str(repair_out)]
                    ff.run_with_progress(args, duration, token, lambda f: rep(0.97 + 0.02 * f, "Corrigindo a cadência dos quadros…"))

                try:
                    repair_with(enc)
                except Exception as exc:  # noqa: BLE001
                    if not enc.gpu:
                        raise
                    log.warning("NVENC falhou ao corrigir timestamps (%s); usando CPU.", exc)
                    enc = resolve_encoder(EncodeSettings(**{**es.__dict__, "encoder": "cpu"}), False, False, ff.list_encoders())
                    repair_with(enc)
                repaired = validate_output(repair_out, duration=duration, width=gb.W, height=gb.H, fps=es.fps,
                                           frames=total, has_audio=has_audio, codec=codec)
                if repaired.ok:
                    os.replace(repair_out, part_out)
                    val = repaired
                    warnings.append("Ajustei automaticamente a cadência de quadros na união das partes para evitar engasgos.")
                else:
                    repair_out.unlink(missing_ok=True)
                    val = repaired
            if not val.ok:
                part_out.unlink(missing_ok=True)
                raise ExportError("O arquivo exportado não passou na verificação e foi descartado:\n- " + "\n- ".join(val.problems))
            os.replace(part_out, out_path)

            # ---------------- histórico (só depois de validado)
            hist_id = None
            if self.history is not None and record_history:
                try:
                    hist_id = self.history.record_export(p.id, p.name, p.montage.current_id, str(out_path), used_segments_for_history(p),
                                                         {"encoder": enc.name, "quality": es.quality, "w": gb.W, "h": gb.H, "fps": es.fps}, duration)
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"O vídeo foi exportado, mas não consegui registrar as partes usadas no histórico: {exc}")
            entry = {"path": str(out_path), "time": time.time(), "duration": round(duration, 3), "encoder": enc.name,
                     "size": out_path.stat().st_size, "history_id": hist_id}
            with p.silent():
                p.export_log.append(entry)
            rep(1.0, "Exportação concluída")
            if progress:
                progress(1.0, "Exportação concluída")
            return ExportResult(out_path, duration, total, out_path.stat().st_size, enc.name, enc.gpu, time.time() - t_start,
                                len(chunks), reused, warnings, val, hist_id, mix_rep, entry)
        finally:
            part_out.unlink(missing_ok=True)
            repair_out.unlink(missing_ok=True)
            shutil.rmtree(work, ignore_errors=True)
            if gate_ctx:
                gate_ctx.__exit__(None, None, None)
