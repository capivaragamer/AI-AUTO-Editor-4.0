from __future__ import annotations

import sys


def main() -> int:
    try:
        from PySide6.QtWidgets import QApplication, QLabel, QMainWindow
    except ImportError as exc:
        raise RuntimeError(
            "PySide6 nao esta instalado. Instale o projeto com: pip install -e ."
        ) from exc

    app = QApplication.instance() or QApplication(sys.argv)
    window = QMainWindow()
    window.setWindowTitle("AI Auto Editor — Capivara Sulista")
    window.resize(1440, 900)
    window.setStyleSheet(
        "QMainWindow { background: #0b1220; color: #e5edf8; }"
        "QLabel { color: #e5edf8; font-size: 16px; padding: 24px; }"
    )
    window.setCentralWidget(
        QLabel("Fundacao clean-room carregada. Modulos do editor ainda em construcao.")
    )
    window.show()
    return app.exec()
