"""AI AUTO EDITOR — ponto de entrada.

Uso:  python main.py             abre o aplicativo
      python main.py --selftest  roda o autoteste da interface com o Qt real (gera relatório e capturas de tela)
      python main.py --version
"""
from __future__ import annotations

import multiprocessing
import os
import sys
import time


def _add_cuda_dll_dirs() -> None:
    """Windows: o Faster-Whisper (CTranslate2) precisa das DLLs cuBLAS/cuDNN. Se vieram por pip (nvidia-cublas-cu12, nvidia-cudnn-cu12)
    ou ficam ao lado do executável (pasta cuda/), registra esses diretórios para o carregador de DLLs."""
    if os.name != "nt":
        return
    from pathlib import Path
    cands: list[Path] = []
    try:
        from app import paths
        cands.append(paths.exe_dir() / "cuda")
        cands.append(paths.models_dir().parent / "cuda")
    except Exception:
        pass
    for base in sys.path:
        nv = Path(base) / "nvidia"
        if nv.is_dir():
            cands += [d / "bin" for d in nv.iterdir() if (d / "bin").is_dir()]
    for d in cands:
        if d.is_dir():
            try:
                os.add_dll_directory(str(d))
                os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
            except OSError:
                pass


def _ensure_stdio() -> None:
    """PyInstaller console=False deixa stdout/stderr como None no Windows."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8", errors="replace")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    _ensure_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    multiprocessing.freeze_support()
    from app.version import APP_NAME, __version__
    if "--version" in argv:
        print(f"{APP_NAME} {__version__}")
        return 0
    _add_cuda_dll_dirs()
    if "--selftest" in argv:
        from ui.selftest import run
        return run(argv)

    from app.logging_setup import install_excepthook, setup_logging
    log = setup_logging()
    log.info("%s %s iniciando (Python %s)", APP_NAME, __version__, sys.version.split()[0])
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPixmap
        from PySide6.QtWidgets import QApplication, QMessageBox, QSplashScreen
    except ImportError as exc:
        print("O PySide6 não está instalado neste Python:", exc, "\nInstale com:  pip install -r requirements.txt", file=sys.stderr)
        return 2

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CapivaraSulista.AIAutoEditor")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("Capivara Sulista")
    from app import paths
    from app.settings import get_settings
    from ui.theme import apply_theme
    settings = get_settings()
    apply_theme(app, settings.ui.ui_scale)
    ico = paths.resource_path("icons", "app.png")
    if ico.exists():
        app.setWindowIcon(QIcon(str(ico)))
    splash = None
    sp = paths.resource_path("splash.png")
    if sp.exists():
        splash = QSplashScreen(QPixmap(str(sp)))
        splash.show()
        app.processEvents()

    def say(msg: str) -> None:
        if splash:
            splash.showMessage("  " + msg, Qt.AlignLeft | Qt.AlignBottom, QColor("#8FA2D9"))
            app.processEvents()

    say("Detectando o hardware (CPU, GPU, NVENC)…")
    from app.context import AppContext
    ctx = AppContext(settings, start_monitor=True)
    say("Montando a interface…")
    from ui.bridge import Bridge, Services
    from ui.main_window import MainWindow
    bridge = Bridge()
    services = Services(ctx, bridge)

    last = {"t": 0.0}

    def on_error(exc: BaseException, text: str) -> None:
        if time.time() - last["t"] < 8:
            return
        last["t"] = time.time()
        bridge.in_main(lambda: QMessageBox.critical(
            None, "Ops! Aconteceu um erro inesperado",
            f"{exc}\n\nO erro foi registrado em:\n{paths.logs_dir() / 'app.log'}\n\nSeu projeto é salvo automaticamente; nada foi perdido."))

    install_excepthook(on_error)
    win = MainWindow(services)
    win.show()
    if splash:
        splash.finish(win)
    log.info("interface pronta")
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
