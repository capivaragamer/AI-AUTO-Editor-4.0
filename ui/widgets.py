"""Componentes visuais reutilizáveis (botões, cartões, interruptor, anel de progresso, linhas de estatística, avisos)."""
from __future__ import annotations

from PySide6.QtCore import Property, QEasingCurve, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider, QSpinBox,
                               QToolButton, QVBoxLayout, QWidget)

from ui.icons import draw_icon, icon
from ui.theme import P


def make_button(text: str = "", icon_name: str = "", role: str = "", tip: str = "", checkable: bool = False, icon_size: int = 18,
                color: str = "#EAF0FF") -> QPushButton:
    b = QPushButton(text)
    if icon_name:
        b.setIcon(icon(icon_name, color, icon_size))
        b.setIconSize(QSize(icon_size, icon_size))
    if role:
        b.setProperty("role", role)
    if tip:
        b.setToolTip(tip)
    b.setCheckable(checkable)
    b.setCursor(Qt.PointingHandCursor)
    return b


def make_tool(icon_name: str, tip: str = "", checkable: bool = False, size: int = 20, color: str = "#EAF0FF") -> QToolButton:
    b = QToolButton()
    b.setIcon(icon(icon_name, color, size))
    b.setIconSize(QSize(size, size))
    b.setToolTip(tip)
    b.setCheckable(checkable)
    b.setCursor(Qt.PointingHandCursor)
    return b


def label(text: str = "", role: str = "", name: str = "", wrap: bool = False) -> QLabel:
    l = QLabel(text)
    if role:
        l.setProperty("role", role)
    if name:
        l.setObjectName(name)
    l.setWordWrap(wrap)
    return l


def hline() -> QFrame:
    f = QFrame()
    f.setFixedHeight(1)
    f.setStyleSheet(f"background: {P['line2']};")
    return f


def repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


class Card(QFrame):
    """Cartão com título opcional. Conteúdo em `.body` (QVBoxLayout)."""

    def __init__(self, title: str = "", icon_name: str = "", parent: QWidget | None = None, object_name: str = "Card") -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 14)
        lay.setSpacing(10)
        self.header = QHBoxLayout()
        self.title_label = label(title, name="Heading")
        if icon_name:
            ic = QLabel()
            ic.setPixmap(icon(icon_name, P["cyan"], 18).pixmap(18, 18))
            self.header.addWidget(ic)
        self.header.addWidget(self.title_label)
        self.header.addStretch(1)
        if title:
            lay.addLayout(self.header)
        self.body = QVBoxLayout()
        self.body.setSpacing(8)
        lay.addLayout(self.body)


class ElidedLabel(QLabel):
    def paintEvent(self, e) -> None:  # noqa: N802
        p = QPainter(self)
        fm = QFontMetrics(self.font())
        p.setPen(self.palette().color(self.foregroundRole()))
        p.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter, fm.elidedText(self.text(), Qt.ElideRight, self.width()))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(20, super().minimumSizeHint().height())


class ToggleSwitch(QAbstractButton):
    """Interruptor azul (Modo Turbo, Snap...)."""

    def __init__(self, checked: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(44, 24)
        self._x = 1.0 if checked else 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._animate)

    def _animate(self, on: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._x)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def get_knob(self) -> float:
        return self._x

    def set_knob(self, v: float) -> None:
        self._x = v
        self.update()

    knob = Property(float, get_knob, set_knob)

    def paintEvent(self, e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        on = QColor(P["blue"]).lighter(105)
        off = QColor("#1B2A66")
        c = QColor(int(off.red() + (on.red() - off.red()) * self._x), int(off.green() + (on.green() - off.green()) * self._x),
                   int(off.blue() + (on.blue() - off.blue()) * self._x))
        p.setPen(QPen(QColor(P["line"]), 1))
        p.setBrush(c)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 6
        x = r.left() + 3 + (r.width() - d - 6) * self._x
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("white"))
        p.drawEllipse(QRectF(x, r.top() + 3, d, d))


class ProgressRing(QWidget):
    """Anel de progresso verde com o percentual no centro (como na referência)."""

    def __init__(self, size: int = 96, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._v = 0.0
        self._text = ""
        self.color = P["green"]

    def set_value(self, v: float, text: str | None = None) -> None:
        self._v = max(0.0, min(1.0, v))
        self._text = text if text is not None else f"{int(round(self._v * 100))}%"
        self.update()

    def paintEvent(self, e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = 9
        r = QRectF(w, w, self.width() - 2 * w, self.height() - 2 * w)
        p.setPen(QPen(QColor("#10226B"), w, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(r, 0, 360 * 16)
        p.setPen(QPen(QColor(self.color), w, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(r, 90 * 16, -int(self._v * 360 * 16))
        p.setPen(QColor(P["text"]))
        f = p.font()
        f.setPixelSize(int(self.height() * 0.24))
        f.setBold(True)
        p.setFont(f)
        p.drawText(self.rect(), Qt.AlignCenter, self._text)


class StatRow(QWidget):
    """Linha: quadradinho colorido com ícone + rótulo + contagem (Momentos de Ação 42...)."""

    def __init__(self, icon_name: str, color: str, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(10)
        self.chip = QLabel()
        self.chip.setFixedSize(24, 24)
        self.chip.setAlignment(Qt.AlignCenter)
        self.chip.setStyleSheet(f"background:{color}; border-radius:6px;")
        self.chip.setPixmap(icon(icon_name, "#FFFFFF", 14).pixmap(14, 14))
        self.text = QLabel(text)
        self.count = QLabel("0")
        self.count.setStyleSheet("font-weight:700;")
        self.count.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(self.chip)
        lay.addWidget(self.text, 1)
        lay.addWidget(self.count)

    def set_count(self, n: int) -> None:
        self.count.setText(str(n))


class Pill(QLabel):
    def __init__(self, text: str = "", color: str = P["blue"], parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.set_color(color)

    def set_color(self, color: str) -> None:
        self.setStyleSheet(f"background:{color}33; color:{color}; border:1px solid {color}88; border-radius:9px; padding:2px 9px; font-size:11px; font-weight:600;")


class SliderRow(QWidget):
    """Rótulo + controle deslizante + caixa numérica, sempre sincronizados. valueChanged(float) só dispara por ação do usuário."""
    valueChanged = Signal(float)

    def __init__(self, text: str, lo: float, hi: float, value: float = 0.0, step: float = 1.0, decimals: int = 0, suffix: str = "",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scale = 10 ** decimals
        self._dec = decimals
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.lbl = QLabel(text)
        self.lbl.setMinimumWidth(84)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(int(lo * self._scale), int(hi * self._scale))
        self.spin = QDoubleSpinBox() if decimals else QSpinBox()
        self.spin.setRange(float(lo), float(hi)) if decimals else self.spin.setRange(int(lo), int(hi))
        self.spin.setSingleStep(float(step) if decimals else max(1, int(step)))
        if decimals:
            self.spin.setDecimals(decimals)
        if suffix:
            self.spin.setSuffix(suffix)
        self.spin.setFixedWidth(84)
        lay.addWidget(self.lbl)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.spin)
        self._busy = False
        self.set_value(value)
        self.slider.valueChanged.connect(self._from_slider)
        self.spin.valueChanged.connect(self._from_spin)

    def _spin_val(self, v: float):
        return float(v) if self._dec else int(round(v))          # PySide6 não converte float -> int sozinho

    def set_value(self, v: float) -> None:
        self._busy = True
        self.slider.setValue(int(round(v * self._scale)))
        self.spin.setValue(self._spin_val(v))
        self._busy = False

    def value(self) -> float:
        return float(self.spin.value())

    def _from_slider(self, iv: int) -> None:
        if self._busy:
            return
        v = iv / self._scale
        self._busy = True
        self.spin.setValue(self._spin_val(v))
        self._busy = False
        self.valueChanged.emit(float(v))

    def _from_spin(self, v: float) -> None:
        if self._busy:
            return
        self._busy = True
        self.slider.setValue(int(round(v * self._scale)))
        self._busy = False
        self.valueChanged.emit(float(v))


class Toast(QFrame):
    """Aviso flutuante (canto inferior direito). Some sozinho."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.hide()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        self.icon = QLabel()
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setMaximumWidth(420)
        lay.addWidget(self.icon)
        lay.addWidget(self.text, 1)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def show_message(self, level: str, message: str, ms: int = 4500) -> None:
        col = {"ok": P["green"], "warn": P["yellow"], "err": P["red"]}.get(level, P["cyan"])
        name = {"ok": "check", "warn": "warn", "err": "x"}.get(level, "info")
        self.icon.setPixmap(icon(name, col, 20).pixmap(20, 20))
        self.text.setText(message)
        self.setStyleSheet(f"QFrame#Card {{ border: 1px solid {col}; }}")
        self.adjustSize()
        self.place()
        self.show()
        self.raise_()
        self._timer.start(ms)

    def place(self) -> None:
        p = self.parentWidget()
        if p:
            self.move(p.width() - self.width() - 24, p.height() - self.height() - 64)


def add_action(menu, text: str, fn, icon_obj=None):
    """Adiciona uma ação ao menu de forma compatível com todas as versões do PySide6 (cria a ação e liga o sinal)."""
    act = menu.addAction(icon_obj, text) if icon_obj is not None else menu.addAction(text)
    act.triggered.connect(lambda _checked=False: fn())
    return act
