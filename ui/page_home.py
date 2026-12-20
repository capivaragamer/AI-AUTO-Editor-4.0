"""Início: acesso rápido, projetos recentes, tarefas em andamento e status do sistema (dados reais)."""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QProgressBar, QVBoxLayout, QWidget

from app import paths
from app.tasks import TaskInfo
from ui.theme import P
from ui.widgets import Card, label, make_button


def fmt_pct(v) -> str:
    return "—" if v is None else f"{v:.0f}%"


class HomePage(QWidget):
    def __init__(self, services, actions, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv, self.ctx, self.act = services, services.ctx, actions
        root = QHBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 12)
        root.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(14)
        hero = Card()
        pm = QPixmap(str(paths.resource_path("hero.png")))
        art = QLabel()
        if not pm.isNull():
            art.setPixmap(pm.scaledToWidth(640, Qt.SmoothTransformation))
        art.setAlignment(Qt.AlignCenter)
        art.setStyleSheet("border-radius: 10px;")
        hero.body.addWidget(art)
        t = label("Bem-vindo ao AI AUTO EDITOR", name="Title")
        t.setStyleSheet("font-size: 22px; font-weight: 800;")
        hero.body.addWidget(t)
        hero.body.addWidget(label("Importe seus vídeos de gameplay, deixe a IA achar a ação, o humor e os momentos importantes — mesmo sem falas — "
                                  "e ajuste tudo à mão numa timeline de verdade.", "muted", wrap=True))
        grid = QGridLayout()
        grid.setSpacing(8)
        btns = [("Novo projeto", "plus", actions.new, ""), ("Abrir projeto", "folder", actions.open, ""),
                ("Importar vídeo", "video", actions.import_video, ""), ("Iniciar edição automática", "sparkles", actions.auto_edit, "primary")]
        for i, (txt, ic, fn, role) in enumerate(btns):
            b = make_button(txt, ic, role, icon_size=20)
            b.setMinimumHeight(46)
            b.clicked.connect(fn)
            grid.addWidget(b, i // 2, i % 2)
        hero.body.addLayout(grid)
        left.addWidget(hero)
        left.addStretch(1)
        root.addLayout(left, 3)
        right = QVBoxLayout()
        right.setSpacing(14)
        rc = Card("Projetos recentes", "clock")
        self.recent = QListWidget()
        self.recent.setMinimumHeight(170)
        rc.body.addWidget(self.recent)
        right.addWidget(rc, 2)
        tc = Card("Tarefas em andamento", "layers")
        self.tasks_box = QVBoxLayout()
        self.none = label("Nenhuma tarefa agora.", "muted")
        self.tasks_box.addWidget(self.none)
        tc.body.addLayout(self.tasks_box)
        right.addWidget(tc, 1)
        sc = Card("Status do sistema", "cpu")
        self.rows: dict[str, QLabel] = {}
        g = QGridLayout()
        for i, (k, name) in enumerate((("cpu", "CPU"), ("ram", "RAM"), ("gpu", "GPU"), ("vram", "VRAM"), ("temp", "Temperatura GPU"), ("enc", "Codificador"),
                                       ("an", "Análise"), ("rd", "Renderização"))):
            g.addWidget(label(name, "muted"), i, 0)
            v = QLabel("—")
            v.setStyleSheet("font-weight:700;")
            self.rows[k] = v
            g.addWidget(v, i, 1, Qt.AlignRight)
        sc.body.addLayout(g)
        right.addWidget(sc, 1)
        root.addLayout(right, 2)
        self._task_rows: dict[int, tuple] = {}
        self.recent.itemDoubleClicked.connect(lambda it: actions.open_path(it.data(Qt.UserRole)))
        services.bridge.telemetry.connect(self.on_telemetry)
        services.bridge.taskChanged.connect(self.on_task)
        self.refresh_recent()
        self.rows["enc"].setText("NVENC (GPU) ✔" if self.ctx.hw.nvenc_h264 else "CPU (x264)")

    def refresh_recent(self) -> None:
        self.recent.clear()
        for r in self.ctx.recents.items()[:12]:
            it = QListWidgetItem(f"{r.get('name', 'Projeto')}\n{time.strftime('%d/%m/%Y %H:%M', time.localtime(r.get('opened', 0)))} · {r.get('clips', 0)} clipes · {Path(r['path']).name}")
            it.setData(Qt.UserRole, r["path"])
            it.setToolTip(r["path"])
            self.recent.addItem(it)
        if not self.recent.count():
            self.recent.addItem("Nenhum projeto ainda — crie o primeiro!")

    def on_telemetry(self, t) -> None:
        self.rows["cpu"].setText(fmt_pct(t.cpu_pct))
        self.rows["ram"].setText("—" if t.ram_used_gb is None else f"{t.ram_used_gb:.1f} / {t.ram_total_gb:.0f} GB ({t.ram_pct:.0f}%)")
        self.rows["gpu"].setText(fmt_pct(t.gpu_pct))
        self.rows["vram"].setText("—" if t.vram_used_gb is None else f"{t.vram_used_gb:.1f} / {t.vram_total_gb:.0f} GB")
        self.rows["temp"].setText("—" if t.gpu_temp_c is None else f"{t.gpu_temp_c:.0f} °C")
        if t.encoder_pct is not None:
            self.rows["enc"].setText(f"NVENC {t.encoder_pct:.0f}%")

    def on_task(self, info: TaskInfo) -> None:
        row = self._task_rows.get(info.id)
        if info.active and row is None:
            box = QWidget()
            l = QVBoxLayout(box)
            l.setContentsMargins(0, 2, 0, 2)
            lab = label(info.name, "muted")
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setTextVisible(False)
            l.addWidget(lab)
            l.addWidget(bar)
            self.tasks_box.addWidget(box)
            self._task_rows[info.id] = (box, lab, bar)
            self.none.hide()
            row = self._task_rows[info.id]
        if row:
            box, lab, bar = row
            bar.setValue(int(info.progress * 1000))
            lab.setText(f"{info.name} — {info.message or ''}")
            if not info.active:
                box.deleteLater()
                self._task_rows.pop(info.id, None)
                if not self._task_rows:
                    self.none.show()
        group = info.group
        key = {"analysis": "an", "export": "rd"}.get(group)
        if key:
            self.rows[key].setText(f"{info.progress:.0%}" if info.active else ("concluída" if info.state == "done" else "—"))
