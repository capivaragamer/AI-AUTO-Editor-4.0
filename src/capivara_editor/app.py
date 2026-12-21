from __future__ import annotations

import sys


def main() -> int:
    try:
        from PySide6.QtWidgets import QApplication
        from capivara_editor.ui.main_window import MainWindow
    except ImportError as exc:
        raise RuntimeError(
            "PySide6 nao esta instalado. Instale o projeto com: pip install -e ."
        ) from exc

    app = QApplication.instance() or QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec()
