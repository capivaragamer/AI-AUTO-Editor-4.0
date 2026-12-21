from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from capivara_editor.core.contracts import MediaAsset, MediaKind
from capivara_editor.core.project import Clip, Project, TrackKind


class ExportError(RuntimeError):
    """Raised when an export cannot be completed or verified."""


@dataclass(frozen=True, slots=True)
class ExportSettings:
    output: Path
    width: int = 1920
    height: int = 1080
    fps: int = 60
    video_codec: str = "auto"
    quality: int = 18
    preset: str = "medium"

    def __post_init__(self) -> None:
        if self.width < 16 or self.height < 16 or self.width % 2 or self.height % 2:
            raise ValueError("resolucao deve ser par e maior ou igual a 16")
        if not 1 <= self.fps <= 240:
            raise ValueError("fps deve ficar entre 1 e 240")
        if self.video_codec not in {"auto", "h264_nvenc", "libx264"}:
            raise ValueError("codec deve ser auto, h264_nvenc ou libx264")
        if not 0 <= self.quality <= 51:
            raise ValueError("quality deve ficar entre 0 e 51")
        if self.preset not in {"ultrafast", "fast", "medium", "slow", "slower"}:
            raise ValueError("preset x264 invalido")


@dataclass(frozen=True, slots=True)
class ExportResult:
    output: Path
    duration_seconds: float
    video_codec: str
    used_nvenc: bool
    file_size: int


class FFmpegExporter:
    """Builds a deterministic filter graph and atomically publishes verified MP4 output."""

    def __init__(
        self,
        ffmpeg: str | Path | None = None,
        ffprobe: str | Path | None = None,
    ) -> None:
        self.ffmpeg = str(ffmpeg or shutil.which("ffmpeg") or "")
        self.ffprobe = str(ffprobe or shutil.which("ffprobe") or "")
        if not self.ffmpeg:
            raise ExportError("FFmpeg nao encontrado no PATH")
        if not self.ffprobe:
            raise ExportError("ffprobe nao encontrado no PATH")

    def available_encoders(self) -> frozenset[str]:
        result = subprocess.run(
            [self.ffmpeg, "-hide_banner", "-encoders"],
            capture_output=True, text=True, timeout=20, check=False,
        )
        if result.returncode:
            raise ExportError(f"nao foi possivel consultar encoders: {result.stderr[-1500:]}")
        return frozenset(
            name for name in ("h264_nvenc", "hevc_nvenc", "libx264")
            if name in result.stdout
        )

    @staticmethod
    def _atempo(speed: float) -> str:
        factors: list[float] = []
        remaining = speed
        while remaining > 2.0:
            factors.append(2.0)
            remaining /= 2.0
        while remaining < 0.5:
            factors.append(0.5)
            remaining /= 0.5
        factors.append(remaining)
        return ",".join(f"atempo={factor:.8f}" for factor in factors)

    def build_command(
        self,
        project: Project,
        assets: dict[str, MediaAsset],
        settings: ExportSettings,
        codec: str,
        output_path: Path | None = None,
    ) -> list[str]:
        if project.duration <= 0:
            raise ExportError("projeto vazio: adicione clipes antes de exportar")
        if codec not in {"h264_nvenc", "libx264"}:
            raise ValueError(f"encoder nao suportado: {codec}")
        video_clips = [
            (track, clip) for track in project.tracks
            if track.kind in {TrackKind.VIDEO, TrackKind.OVERLAY} and not track.muted
            for clip in track.clips if not clip.muted
        ]
        audio_clips = [
            (track, clip) for track in project.tracks if track.kind is TrackKind.AUDIO
            for clip in track.clips if not track.muted and not clip.muted
        ]
        if not video_clips:
            raise ExportError("nao ha clipes de video na timeline")

        ordered_inputs: list[tuple[Clip, MediaAsset, bool]] = []
        audio_indexes: list[tuple[int, Clip]] = []
        for track, clip in video_clips:
            asset = assets.get(clip.asset_id)
            if asset is None or not asset.path.is_file():
                raise ExportError(f"arquivo de video ausente: {clip.asset_id}")
            if asset.kind is not MediaKind.VIDEO:
                raise ExportError(f"faixa de video requer arquivo de video: {asset.path}")
            input_index = len(ordered_inputs)
            ordered_inputs.append((clip, asset, False))
            if asset.has_audio:
                audio_indexes.append((input_index, clip))
        for track, clip in audio_clips:
            asset = assets.get(clip.asset_id)
            if asset is None or not asset.path.is_file():
                raise ExportError(f"arquivo de audio ausente: {clip.asset_id}")
            if asset.kind is not MediaKind.AUDIO:
                raise ExportError(f"arquivo nao e audio na faixa de audio: {asset.path}")
            input_index = len(ordered_inputs)
            ordered_inputs.append((clip, asset, True))
            audio_indexes.append((input_index, clip))

        args = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
        for _, asset, _ in ordered_inputs:
            args.extend(["-i", str(asset.path)])

        filters = [
            f"color=c=black:s={settings.width}x{settings.height}:r={settings.fps}:d={project.duration:.9f},format=yuv420p[base0]"
        ]
        current = "base0"
        for index, (clip, asset, is_audio) in enumerate(ordered_inputs):
            if is_audio:
                continue
            end = clip.timeline_end
            filters.append(
                f"[{index}:v:0]trim=start={clip.source_in:.9f}:end={clip.source_out:.9f},"
                f"setpts=(PTS-STARTPTS)/{clip.speed:.9f}+{clip.timeline_start:.9f}/TB,"
                f"scale={settings.width}:{settings.height}:force_original_aspect_ratio=decrease,"
                f"pad={settings.width}:{settings.height}:(ow-iw)/2:(oh-ih)/2,"
                f"setsar=1,fps={settings.fps},format=yuv420p[v{index}]"
            )
            next_base = f"base{index + 1}"
            filters.append(
                f"[{current}][v{index}]overlay=eof_action=pass:shortest=0:"
                f"enable='between(t,{clip.timeline_start:.9f},{end:.9f})'[{next_base}]"
            )
            current = next_base

        args.extend(["-filter_complex", ";".join(filters), "-map", f"[{current}]"])
        if audio_indexes:
            audio_filters = []
            labels = []
            for index, clip in audio_indexes:
                label = f"a{index}"
                audio_filters.append(
                    f"[{index}:a:0]atrim=start={clip.source_in:.9f}:end={clip.source_out:.9f},"
                    f"asetpts=PTS-STARTPTS,{self._atempo(clip.speed)},"
                    f"adelay={round(clip.timeline_start * 1000)}:all=1,"
                    f"apad=whole_dur={project.duration:.9f},atrim=duration={project.duration:.9f}[{label}]"
                )
                labels.append(f"[{label}]")
            audio_filters.append(
                f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:normalize=0,"
                f"alimiter=limit=0.95[aout]"
            )
            args[args.index("-filter_complex") + 1] += ";" + ";".join(audio_filters)
            args.extend(["-map", "[aout]", "-c:a", "aac", "-b:a", "320k"])
        else:
            args.append("-an")

        if codec == "h264_nvenc":
            args.extend([
                "-c:v", "h264_nvenc", "-preset", "p5",
                "-rc", "vbr", "-cq", str(settings.quality),
                "-b:v", "0",
            ])
        else:
            args.extend([
                "-c:v", "libx264", "-preset", settings.preset,
                "-crf", str(settings.quality),
            ])
        args.extend([
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            "-t", f"{project.duration:.9f}",
            str(output_path or settings.output),
        ])
        return args

    def _verify(self, path: Path, expected_duration: float) -> None:
        if not path.is_file() or path.stat().st_size < 1024:
            raise ExportError("FFmpeg nao gerou um arquivo de saida valido")
        result = subprocess.run(
            [self.ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=30, check=False,
        )
        if result.returncode:
            raise ExportError(f"ffprobe rejeitou o arquivo exportado: {result.stderr[-1500:]}")
        try:
            duration = float(json.loads(result.stdout)["format"]["duration"])
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ExportError("duracao do arquivo exportado nao pode ser verificada") from exc
        tolerance = max(0.25, expected_duration * 0.005)
        if duration <= 0 or abs(duration - expected_duration) > tolerance:
            raise ExportError(
                f"duracao exportada inesperada: {duration:.3f}s "
                f"(projeto {expected_duration:.3f}s, tolerancia {tolerance:.3f}s)"
            )

    def export(
        self,
        project: Project,
        assets: dict[str, MediaAsset],
        settings: ExportSettings,
        cancel_event: threading.Event | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> ExportResult:
        output = Path(settings.output).expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        if output.suffix.lower() != ".mp4":
            raise ExportError("nesta versao, o formato de saida deve ser MP4")
        temporary = output.with_name(f".{output.stem}.{os.getpid()}.partial.mp4")
        if temporary.exists():
            temporary.unlink()
        encoders = self.available_encoders()
        requested = settings.video_codec
        if requested == "auto":
            candidates = ["h264_nvenc", "libx264"] if "h264_nvenc" in encoders else ["libx264"]
        elif requested == "h264_nvenc":
            candidates = ["h264_nvenc", "libx264"] if "libx264" in encoders else ["h264_nvenc"]
        else:
            candidates = ["libx264"]
        last_error = ""
        for codec in candidates:
            if codec not in encoders:
                if codec == "h264_nvenc":
                    last_error = "encoder NVENC nao esta disponivel nesta instalacao do FFmpeg"
                else:
                    last_error = "encoder libx264 nao esta disponivel nesta instalacao do FFmpeg"
                continue
            command = self.build_command(project, assets, settings, codec, temporary)
            if on_log:
                on_log(f"Iniciando exportacao com {codec}")
            with subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True) as process:
                while process.poll() is None:
                    if cancel_event is not None and cancel_event.is_set():
                        process.terminate()
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                        temporary.unlink(missing_ok=True)
                        raise ExportError("exportacao cancelada pelo usuario")
                    time.sleep(0.1)
                stderr = process.stderr.read() if process.stderr else ""
                code = process.returncode
            if code == 0:
                try:
                    self._verify(temporary, project.duration)
                    temporary.replace(output)
                    return ExportResult(
                        output=output, duration_seconds=project.duration,
                        video_codec=codec, used_nvenc=codec == "h264_nvenc",
                        file_size=output.stat().st_size,
                    )
                except Exception:
                    temporary.unlink(missing_ok=True)
                    raise
            last_error = stderr[-4000:] or f"FFmpeg encerrou com codigo {code}"
            temporary.unlink(missing_ok=True)
            if codec == "h264_nvenc" and "libx264" in candidates:
                if on_log:
                    on_log("NVENC falhou; tentando fallback libx264")
                continue
            break
        raise ExportError(f"falha na exportacao: {last_error}")
