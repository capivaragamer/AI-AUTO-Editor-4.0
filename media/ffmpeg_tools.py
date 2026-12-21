"""Acesso ao FFmpeg/FFprobe: localização, execução sem janela, progresso real e cancelamento."""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import threading
from functools import lru_cache
from pathlib import Path
from typing import Callable, Sequence

from app import paths
from app.errors import DependencyError, MediaError
from app.tasks import CancelToken, Cancelled

log = logging.getLogger("aae.ffmpeg")

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
BELOW_NORMAL = 0x00004000 if os.name == "nt" else 0


def _candidates(name: str) -> list[Path]:
    exe = name + (".exe" if os.name == "nt" else "")
    out: list[Path] = []
    try:
        from app.settings import get_settings
        cfg = get_settings().ffmpeg_path
        if cfg:
            p = Path(cfg)
            out.append(p / exe if p.is_dir() else p.with_name(exe))
    except Exception:
        pass
    out += [paths.exe_dir() / "ffmpeg" / exe, paths.exe_dir() / "ffmpeg" / "bin" / exe,
            paths.app_root() / "ffmpeg" / exe, paths.app_root() / "ffmpeg" / "bin" / exe]
    return out


@lru_cache(maxsize=8)
def find_tool(name: str = "ffmpeg") -> str:
    for c in _candidates(name):
        if c.exists():
            return str(c)
    w = shutil.which(name)
    if w:
        return w
    raise DependencyError(
        f"Não encontrei o {name}. Reinstale o AI AUTO EDITOR (ele inclui o FFmpeg) ou indique a pasta do FFmpeg em Configurações → Desempenho.",
        f"procurado em: {[str(c) for c in _candidates(name)]}")


def reset_tool_cache() -> None:
    find_tool.cache_clear()
    list_encoders.cache_clear()


def _flags(low_priority: bool) -> int:
    return NO_WINDOW | (BELOW_NORMAL if low_priority else 0)


def run(args: Sequence[str], timeout: float | None = None, check: bool = True, binary: bool = False,
        low_priority: bool = False, input_bytes: bytes | None = None) -> subprocess.CompletedProcess:
    """Executa um comando (primeiro item pode ser 'ffmpeg'/'ffprobe')."""
    cmd = list(map(str, args))
    if cmd[0] in ("ffmpeg", "ffprobe"):
        cmd[0] = find_tool(cmd[0])
    kw: dict = dict(capture_output=True, timeout=timeout, input=input_bytes)
    if os.name == "nt":
        kw["creationflags"] = _flags(low_priority)
    elif low_priority:
        kw["preexec_fn"] = lambda: os.nice(8)
    if not binary:
        kw.update(text=True, encoding="utf-8", errors="replace")
    try:
        r = subprocess.run(cmd, **kw)
    except subprocess.TimeoutExpired as exc:
        raise MediaError("O FFmpeg demorou demais para responder.", str(exc)) from exc
    if check and r.returncode != 0:
        err = r.stderr if isinstance(r.stderr, str) else r.stderr.decode("utf-8", "replace")
        raise MediaError("O FFmpeg não conseguiu processar o arquivo.", _tail(err))
    return r


def _tail(text: str, n: int = 900) -> str:
    return text.strip()[-n:]


def popen(args: Sequence[str], low_priority: bool = False, stdin: bool = False, bufsize: int = 0, **kw) -> subprocess.Popen:
    cmd = list(map(str, args))
    if cmd[0] in ("ffmpeg", "ffprobe"):
        cmd[0] = find_tool(cmd[0])
    opts: dict = dict(stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=bufsize, **kw)
    if stdin:
        opts["stdin"] = subprocess.PIPE
    else:
        opts["stdin"] = subprocess.DEVNULL
    if os.name == "nt":
        opts["creationflags"] = _flags(low_priority)
    elif low_priority:
        opts["preexec_fn"] = lambda: os.nice(8)
    return subprocess.Popen(cmd, **opts)


def drain_stderr(proc: subprocess.Popen, keep: int = 6000) -> bytearray:
    """Lê o stderr em paralelo (evita travar o FFmpeg quando ele escreve muito) e guarda só o final."""
    buf = bytearray()

    def pump() -> None:
        try:
            for chunk in iter(lambda: proc.stderr.read(4096), b""):
                buf.extend(chunk)
                if len(buf) > keep * 2:
                    del buf[:-keep]
        except Exception:
            pass
        finally:
            try:
                proc.stderr.close()
            except Exception:
                pass

    threading.Thread(target=pump, daemon=True).start()
    return buf


def run_with_progress(args: Sequence[str], total_seconds: float, token: CancelToken | None = None,
                      on_progress: Callable[[float], None] | None = None, low_priority: bool = False) -> str:
    """Roda `ffmpeg -progress pipe:1` e reporta fração REAL (tempo de saída / duração total). Devolve o stderr final.
    Cancelar mata o processo e levanta Cancelled (quem chamou limpa os arquivos parciais)."""
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", *map(str, args)]
    proc = popen(cmd, low_priority=low_priority, bufsize=1 << 16)
    err = drain_stderr(proc)
    killed = {"v": False}

    def kill() -> None:
        killed["v"] = True
        # No Windows, matar apenas o processo pai pode deixar processos filhos do FFmpeg
        # segurando os pipes/arquivos. taskkill /T encerra a árvore inteira.
        if os.name == "nt" and proc.poll() is None:
            try:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=3, creationflags=NO_WINDOW, check=False)
            except Exception:
                pass
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:
            pass

    if token:
        token.on_cancel(kill)
    try:
        for raw in iter(proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    us = int(line.split("=", 1)[1])
                except ValueError:
                    continue
                if us >= 0 and total_seconds > 0 and on_progress:
                    on_progress(min(0.999, us / 1e6 / total_seconds))
    finally:
        proc.wait()
        try:
            proc.stdout.close()
        except Exception:
            pass
    if killed["v"] or (token and token.cancelled):
        raise Cancelled()
    text = bytes(err).decode("utf-8", "replace")
    if proc.returncode != 0:
        raise MediaError("O FFmpeg terminou com erro.", _tail(text))
    if on_progress:
        on_progress(1.0)
    return text


@lru_cache(maxsize=1)
def ffmpeg_version() -> str:
    try:
        out = run(["ffmpeg", "-hide_banner", "-version"], timeout=15).stdout
        m = re.search(r"ffmpeg version (\S+)", out)
        return m.group(1) if m else out.splitlines()[0]
    except Exception as exc:  # noqa: BLE001
        return f"indisponível ({exc})"


@lru_cache(maxsize=1)
def list_encoders() -> frozenset[str]:
    try:
        out = run(["ffmpeg", "-hide_banner", "-encoders"], timeout=20).stdout
    except Exception:
        return frozenset()
    names = set()
    for line in out.splitlines():
        m = re.match(r"\s*[VAS][\w.]{5}\s+(\S+)\s", line)
        if m:
            names.add(m.group(1))
    return frozenset(names)


def has_filter(name: str) -> bool:
    try:
        out = run(["ffmpeg", "-hide_banner", "-filters"], timeout=20).stdout
        return re.search(rf"\s{re.escape(name)}\s", out) is not None
    except Exception:
        return False
