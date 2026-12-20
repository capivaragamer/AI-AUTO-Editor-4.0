"""Diálogos: decisão de reutilização, histórico de exportações, novo projeto e verificação do sistema."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout)

from ai.montage import format_duration
from editor.model import ProjectSettings
from timeline.geometry import fmt_time
from ui.theme import P
from ui.widgets import label, make_button


class ReuseDecisionDialog(QDialog):
    """Falta material inédito: o programa NUNCA reutiliza em silêncio — quem decide é você."""

    def __init__(self, plan, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Não há partes inéditas suficientes")
        self.setMinimumWidth(520)
        self.choice = "cancel"
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addWidget(label("Não há partes inéditas suficientes para esta duração", name="Title"))
        lay.addWidget(label(
            f"Você pediu <b>{format_duration(plan.target_seconds)}</b>, mas só existem <b>{format_duration(plan.total_seconds)}</b> de partes que ainda "
            f"não saíram em nenhum vídeo exportado (material inédito aproveitável: {format_duration(plan.available_seconds)}).", wrap=True))
        if plan.reuse_extra_seconds > 0:
            lay.addWidget(label(f"Permitindo reutilização, há mais <b>{format_duration(plan.reuse_extra_seconds)}</b> de material já usado que poderia completar o vídeo.", "muted", wrap=True))
        lay.addWidget(label("O que prefere fazer?", name="Heading"))
        b1 = make_button(f"Gerar só com as partes inéditas ({format_duration(plan.total_seconds)})", "check", "primary")
        b2 = make_button("Permitir reutilização e completar a duração (os trechos reutilizados ficam marcados)", "refresh")
        b3 = make_button("Cancelar", "x", "flat")
        b1.clicked.connect(lambda: self._set("partial"))
        b2.clicked.connect(lambda: self._set("reuse"))
        b3.clicked.connect(self.reject)
        for b in (b1, b2, b3):
            lay.addWidget(b)

    def _set(self, c: str) -> None:
        self.choice = c
        self.accept()


class HistoryDialog(QDialog):
    """Histórico persistente de montagens exportadas: o que já foi usado (e como liberar partes)."""

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle("Histórico de montagens exportadas")
        self.resize(860, 520)
        lay = QVBoxLayout(self)
        lay.addWidget(label("Montagens exportadas e partes usadas", name="Title"))
        lay.addWidget(label("Cada exportação concluída registra os trechos REAIS dos vídeos originais que foram usados. "
                            "“Partes inéditas” evita todos eles. Excluir uma linha libera aquelas partes para novas montagens.", "muted", wrap=True))
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Data", "Projeto", "Arquivo", "Duração", "Trechos", "Codificador"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        lay.addWidget(self.table, 1)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setProperty("role", "muted")
        lay.addWidget(self.detail)
        row = QHBoxLayout()
        b1 = make_button("Excluir do histórico (libera as partes)", "trash")
        b2 = make_button("Limpar todo o histórico", "x")
        b3 = make_button("Fechar", "", "primary")
        for b in (b1, b2):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(b3)
        lay.addLayout(row)
        b1.clicked.connect(self._delete)
        b2.clicked.connect(self._clear)
        b3.clicked.connect(self.accept)
        self.table.itemSelectionChanged.connect(self._show_detail)
        self.reload()

    def reload(self) -> None:
        self.rows = self.ctx.history.list_exports()
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            vals = [time.strftime("%d/%m/%Y %H:%M", time.localtime(r.exported_at)), r.project_name, Path(r.output_path).name,
                    fmt_time(r.duration), str(r.segments), r.settings.get("encoder", "")]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                it.setToolTip(r.output_path)
                self.table.setItem(i, c, it)
        self.detail.setText("" if self.rows else "Nenhuma montagem exportada ainda: todas as partes dos seus vídeos estão disponíveis.")

    def _current(self):
        r = self.table.currentRow()
        return self.rows[r] if 0 <= r < len(self.rows) else None

    def _show_detail(self) -> None:
        rec = self._current()
        if not rec:
            return
        segs = self.ctx.history.export_segments(rec.id)
        self.detail.setText(f"{len(segs)} trecho(s): " + "; ".join(f"{s['name'] or 'vídeo'} {fmt_time(s['start'])}–{fmt_time(s['end'])}" + (" (reutilizado)" if s["reused"] else "") for s in segs[:14]) + ("…" if len(segs) > 14 else ""))

    def _delete(self) -> None:
        rec = self._current()
        if rec and QMessageBox.question(self, "Excluir do histórico", "As partes usadas nesta exportação voltarão a contar como inéditas. Continuar?") == QMessageBox.Yes:
            self.ctx.history.delete_export(rec.id)
            self.reload()

    def _clear(self) -> None:
        if QMessageBox.question(self, "Limpar histórico", "Apagar TODO o histórico? Todas as partes dos seus vídeos voltarão a contar como inéditas.") == QMessageBox.Yes:
            self.ctx.history.clear()
            self.reload()


class NewProjectDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Novo projeto")
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        lay.addWidget(label("Novo projeto", name="Title"))
        form = QFormLayout()
        self.name = QLineEdit("Meu vídeo")
        self.preset = QComboBox()
        for t, w, h in (("Horizontal 1080p (YouTube)", 1920, 1080), ("Horizontal 1440p", 2560, 1440), ("Horizontal 4K", 3840, 2160),
                        ("Horizontal 720p", 1280, 720), ("Vertical 1080×1920 (Shorts/Reels)", 1080, 1920), ("Quadrado 1080×1080", 1080, 1080)):
            self.preset.addItem(t, (w, h))
        self.fps = QComboBox()
        for f in (60, 30, 24, 25, 50):
            self.fps.addItem(f"{f} fps", f)
        form.addRow("Nome", self.name)
        form.addRow("Formato", self.preset)
        form.addRow("Quadros por segundo", self.fps)
        lay.addLayout(form)
        row = QHBoxLayout()
        ok = make_button("Criar projeto", "check", "primary")
        cancel = make_button("Cancelar", "", "flat")
        ok.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)

    def values(self) -> tuple[str, ProjectSettings]:
        w, h = self.preset.currentData()
        return self.name.text().strip() or "Meu vídeo", ProjectSettings(width=w, height=h, fps_num=int(self.fps.currentData()), fps_den=1)


class SystemCheckDialog(QDialog):
    def __init__(self, checks, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Verificação do sistema")
        self.setMinimumWidth(640)
        lay = QVBoxLayout(self)
        lay.addWidget(label("Requisitos e componentes", name="Title"))
        for c in checks:
            row = QHBoxLayout()
            mark = QLabel("✔" if c.ok else ("✖" if c.critical else "!"))
            mark.setStyleSheet(f"color:{P['green'] if c.ok else (P['red'] if c.critical else P['yellow'])}; font-size:16px; font-weight:700;")
            mark.setFixedWidth(22)
            col = QVBoxLayout()
            col.addWidget(label(c.name, name="Heading"))
            col.addWidget(label(c.detail + ("" if c.ok or not c.fix else f"  → {c.fix}"), "muted", wrap=True))
            row.addWidget(mark, 0, Qt.AlignTop)
            row.addLayout(col, 1)
            lay.addLayout(row)
        b = make_button("Fechar", "", "primary")
        b.clicked.connect(self.accept)
        lay.addWidget(b, 0, Qt.AlignRight)
