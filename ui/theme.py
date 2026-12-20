"""Tema AI AUTO EDITOR: azul-marinho cinematográfico, azul elétrico nos destaques (paleta amostrada da imagem de referência)."""
from __future__ import annotations

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from app import paths

P = {
    "bg0": "#02061A", "bg1": "#040B26", "bg2": "#071238", "bg3": "#0B1A4D", "card": "#06102E", "card2": "#091845",
    "line": "#12308F", "line2": "#0D2266", "glow": "#1F5BFF",
    "blue": "#1F6BFF", "blue2": "#2F8BFF", "cyan": "#38A8FF", "blue_dark": "#0A3FD1",
    "text": "#EAF0FF", "muted": "#8C9AC8", "dim": "#5C6A99",
    "green": "#1FE07A", "red": "#FF3B6B", "orange": "#FF8A3D", "yellow": "#FFC44D", "purple": "#8A5CFF",
}
FONT = "Inter"


def load_fonts() -> str:
    family = FONT
    for f in ("Inter-Regular.otf", "Inter-Medium.otf", "Inter-SemiBold.otf", "Inter-Bold.otf"):
        p = paths.resource_path("fonts", f)
        if p.exists():
            QFontDatabase.addApplicationFont(str(p))
    if FONT not in QFontDatabase.families():
        family = QApplication.font().family()
    return family


STYLE = """
* { font-family: "%(font)s"; font-size: 13px; color: %(text)s; outline: 0; }
QMainWindow, QDialog, QWidget#Root { background: %(bg0)s; }
QWidget { background: transparent; }
QToolTip { background: %(bg3)s; color: %(text)s; border: 1px solid %(line)s; padding: 5px 8px; border-radius: 6px; }

QFrame#Card, QWidget#Card { background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 %(card2)s, stop:1 %(card)s);
    border: 1px solid %(line2)s; border-radius: 12px; }
QFrame#Panel { background: %(card)s; border: 1px solid %(line2)s; border-radius: 12px; }
QFrame#Sidebar { background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #030B2A, stop:1 #020722); border-right: 1px solid %(line2)s; }
QFrame#TopBar { background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #061239, stop:1 #030A27); border-bottom: 1px solid %(line2)s; }
QFrame#StatusBar { background: #030921; border-top: 1px solid %(line2)s; }
QFrame#Chip { background: %(bg2)s; border: 1px solid %(line2)s; border-radius: 10px; }

QLabel#Title { font-size: 17px; font-weight: 700; }
QLabel#Heading { font-size: 14px; font-weight: 700; }
QLabel[role="muted"] { color: %(muted)s; }
QLabel[role="dim"] { color: %(dim)s; font-size: 11px; }
QLabel[role="ok"] { color: %(green)s; }
QLabel[role="warn"] { color: %(yellow)s; }
QLabel[role="err"] { color: %(red)s; }

QPushButton { background: %(bg3)s; border: 1px solid %(line)s; border-radius: 9px; padding: 7px 14px; font-weight: 600; }
QPushButton:hover { background: #10256B; border-color: %(blue2)s; }
QPushButton:pressed { background: #0A1A55; }
QPushButton:disabled { color: %(dim)s; background: %(bg1)s; border-color: %(line2)s; }
QPushButton[role="primary"] { background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #2F8BFF, stop:1 #0A4DE0); border: 1px solid #5AA8FF; color: white; }
QPushButton[role="primary"]:hover { background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #4C9DFF, stop:1 #1B62F2); }
QPushButton[role="primary"]:disabled { background: #14307A; color: #7F93D0; border-color: #1B3A91; }
QPushButton[role="flat"] { background: transparent; border: 1px solid transparent; padding: 6px 10px; }
QPushButton[role="flat"]:hover { background: %(bg3)s; border-color: %(line)s; }
QPushButton[role="nav"] { text-align: left; padding: 10px 14px; border-radius: 10px; background: transparent; border: 1px solid transparent; font-weight: 600; color: #C9D6FF; }
QPushButton[role="nav"]:hover { background: #0A1A55; }
QPushButton[role="nav"]:checked { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #1D6BFF, stop:1 #0B47D9); color: white; border: 1px solid #4F9BFF; }
QPushButton[role="tab"] { background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #0A1A55, stop:1 #061238); border: 1px solid %(line)s; border-radius: 11px; padding: 10px 16px; font-weight: 600; }
QPushButton[role="tab"]:hover { border-color: %(blue2)s; }
QPushButton[role="tab"]:checked { background: qlineargradient(x1:0,y1:0,x2:0,y2:1, stop:0 #2F8BFF, stop:1 #0A47D6); border: 1px solid #7DB8FF; color: white; }
QPushButton[role="chip"] { padding: 5px 12px; border-radius: 12px; font-size: 12px; background: %(bg2)s; }
QPushButton[role="chip"]:checked { background: #14409F; border-color: %(blue2)s; color: white; }
QToolButton { background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 5px; }
QToolButton:hover { background: %(bg3)s; border-color: %(line)s; }
QToolButton:checked { background: #14409F; border-color: %(blue2)s; }

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit { background: %(bg1)s; border: 1px solid %(line)s; border-radius: 8px; padding: 6px 9px; selection-background-color: %(blue)s; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border-color: %(cyan)s; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox QAbstractItemView { background: %(bg2)s; border: 1px solid %(line)s; selection-background-color: %(blue)s; outline: 0; }
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { width: 0; }
QCheckBox { spacing: 8px; }
QCheckBox::indicator { width: 18px; height: 18px; border-radius: 5px; border: 1px solid %(line)s; background: %(bg1)s; }
QCheckBox::indicator:checked { background: %(blue)s; border-color: %(cyan)s; }
QSlider::groove:horizontal { height: 5px; background: %(bg3)s; border-radius: 2px; }
QSlider::sub-page:horizontal { background: %(blue2)s; border-radius: 2px; }
QSlider::handle:horizontal { width: 15px; height: 15px; margin: -6px 0; border-radius: 8px; background: white; border: 2px solid %(blue2)s; }
QProgressBar { background: %(bg1)s; border: 1px solid %(line2)s; border-radius: 6px; height: 10px; text-align: center; color: transparent; }
QProgressBar::chunk { background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #1F6BFF, stop:1 #38A8FF); border-radius: 5px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #1B3A91; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: %(blue)s; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #1B3A91; border-radius: 4px; min-width: 30px; }
QScrollBar::handle:horizontal:hover { background: %(blue)s; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { background: none; border: none; width: 0; height: 0; }
QListWidget, QTreeWidget, QTableWidget, QListView { background: transparent; border: none; }
QListWidget::item { border-radius: 8px; padding: 4px; }
QListWidget::item:selected, QTableWidget::item:selected, QTreeWidget::item:selected { background: #14409F; }
QListWidget::item:hover { background: %(bg3)s; }
QHeaderView::section { background: %(bg2)s; border: none; border-bottom: 1px solid %(line2)s; padding: 6px; font-weight: 600; color: %(muted)s; }
QTableWidget { gridline-color: %(line2)s; }
QMenu { background: %(bg2)s; border: 1px solid %(line)s; border-radius: 10px; padding: 6px; }
QMenu::item { padding: 7px 22px 7px 14px; border-radius: 6px; }
QMenu::item:selected { background: %(blue)s; }
QMenu::separator { height: 1px; background: %(line2)s; margin: 5px 8px; }
QSplitter::handle { background: transparent; }
QSplitter::handle:hover { background: %(line)s; }
QTabWidget::pane { border: none; }
QTabBar::tab { background: transparent; padding: 9px 16px; border-bottom: 2px solid transparent; font-weight: 600; color: %(muted)s; }
QTabBar::tab:selected { color: white; border-bottom: 2px solid %(blue2)s; }
QGroupBox { border: 1px solid %(line2)s; border-radius: 10px; margin-top: 14px; padding: 12px 8px 8px 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 6px; color: %(muted)s; font-weight: 600; }
QScrollArea { border: none; background: transparent; }
"""


def apply_theme(app: QApplication, scale: float = 1.0) -> str:
    fam = load_fonts()
    f = QFont(fam)
    f.setPixelSize(max(10, int(round(13 * scale))))
    app.setFont(f)
    app.setStyleSheet(STYLE % {**P, "font": fam})
    return fam
