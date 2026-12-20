"""Logging em arquivo (rotativo) + console, e gancho para exceções não tratadas."""
from __future__ import annotations

import logging
import sys
import threading
import traceback
from logging.handlers import RotatingFileHandler

from app import paths

_configured = False


def setup_logging(level: int = logging.INFO, console: bool = True) -> logging.Logger:
    global _configured
    log = logging.getLogger("aae")
    if _configured:
        return log
    log.setLevel(level)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    try:
        fh = RotatingFileHandler(paths.logs_dir() / "app.log", maxBytes=2_000_000, backupCount=4, encoding="utf-8")
        fh.setFormatter(fmt)
        log.addHandler(fh)
    except OSError:
        pass
    if console and sys.stderr is not None:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(fmt)
        log.addHandler(sh)
    _configured = True
    return log


def install_excepthook(on_error=None) -> None:
    """Registra exceções não tratadas (thread principal e threads) e avisa a interface."""
    log = logging.getLogger("aae")

    def hook(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        log.error("Exceção não tratada:\n%s", text)
        if on_error:
            try:
                on_error(exc, text)
            except Exception:
                pass

    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)
