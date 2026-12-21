"""Janela principal do AI AUTO EDITOR."""
from __future__ import annotations

import logging
import time
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QCloseEvent, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton,
                               QStackedWidget, QVBoxLayout, QWidget)

from app import paths
from app.errors import AppError
from app.version import APP_NAME, PROJECT_EXT, __version__
from ui.dialogs import NewProjectDialog, SystemCheckDialog
from ui.icons import icon
from ui.page_edit import EditPage
from ui.page_home import HomePage
from ui.page_others import AboutPage, ExportPage, LibraryPage, ModelsPage, ProjectsPage
from ui.page_settings import SettingsPage
from ui.preview_widget import PreviewController
from ui.theme import P
from ui.widgets import Toast, ToggleSwitch, label, make_button

log = logging.getLogger("aae.window")
NAV = [("home", "Início", "home"), ("edit", "Edição IA", "bolt"), ("library", "Biblioteca de Mídia", "folder"), ("projects", "Projetos", "layers"),
       ("models", "Modelos", "cpu"), ("export", "Exportação", "rocket"), ("settings", "Configurações", "gear"), ("about", "Sobre", "info")]


def pct(v) -> str:
    return "—" if v is None else f"{v:.0f}%"


class MainWindow(QMainWindow):
    def __init__(self, services) -> None:
        super().__init__()
        self.sv, self.ctx = services, services.ctx
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(icon("bolt", P["blue2"], 64))
        ico = paths.resource_path("icons", "app.png")
        if ico.exists():
            from PySide6.QtGui import QIcon
            self.setWindowIcon(QIcon(str(ico)))
        self.resize(1560, 940)
        self.setMinimumSize(1180, 720)
        self.preview = PreviewController(services)
        self.actions = SimpleNamespace(new=self.new_project, open=self.open_project, open_path=self.open_path, save=self.save_project,
                                       save_as=self.save_project_as, import_video=self.import_video, auto_edit=self.auto_edit, open_backup=self.open_backup)
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._top_bar())
        mid = QHBoxLayout()
        mid.setSpacing(0)
        mid.addWidget(self._sidebar())
        self.stack = QStackedWidget()
        mid.addWidget(self.stack, 1)
        outer.addLayout(mid, 1)
        outer.addWidget(self._status_bar())
        # ---------------- páginas
        self.edit = EditPage(services, self.preview)
        self.pages = {"home": HomePage(services, self.actions), "edit": self.edit, "library": LibraryPage(services, self.edit),
                      "projects": ProjectsPage(services, self.actions), "models": ModelsPage(services), "export": ExportPage(services),
                      "settings": SettingsPage(services, self.preview), "about": AboutPage(services)}
        for k, _t, _i in NAV:
            self.stack.addWidget(self.pages[k])
        self.toast = Toast(self)
        # ---------------- ligações
        services.bridge.toast.connect(self.toast.show_message)
        services.bridge.telemetry.connect(self.on_telemetry)
        services.bridge.taskChanged.connect(self.on_task)
        services.navigate.connect(self.on_navigate)
        services.projectChanged.connect(lambda _cs: self.refresh_status())
        self.ctx.monitor.add_listener(lambda t: services.bridge.telemetry.emit(t))
        self.autosave = QTimer(self)
        self.autosave.setInterval(4000)
        self.autosave.timeout.connect(self._autosave_tick)
        self.autosave.start()
        self._global_shortcuts()
        self.go("home")
        self.refresh_status()
        QTimer.singleShot(400, self._first_run)

    # ================================================================== construção
    def _top_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("TopBar")
        bar.setFixedHeight(64)
        l = QHBoxLayout(bar)
        l.setContentsMargins(16, 6, 16, 6)
        l.setSpacing(12)
        logo = QLabel()
        logo.setPixmap(QPixmap(str(paths.resource_path("mascot", "clapper.png"))).scaled(44, 42, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        l.addWidget(logo)
        t = QLabel(f"<b>{APP_NAME}</b> <span style='color:{P['cyan']}'>{__version__}</span>")
        t.setStyleSheet("font-size:17px;")
        l.addWidget(t)
        l.addSpacing(18)
        banner = QFrame()
        banner.setObjectName("Chip")
        bl = QHBoxLayout(banner)
        bl.setContentsMargins(12, 4, 14, 4)
        crown = QLabel()
        crown.setPixmap(icon("crown", P["yellow"], 22).pixmap(22, 22))
        bl.addWidget(crown)
        bl.addWidget(QLabel("<b>Capivara Sulista</b> - Criando os melhores momentos!"))
        l.addWidget(banner)
        l.addStretch(1)
        hw = self.ctx.hw
        self.tele_widgets: list[QWidget] = []
        for ic, top, sub in (("cpu", hw.short_cpu, f"{hw.threads} threads · {hw.ram_total_gb:.0f} GB RAM"),
                             ("target", hw.short_gpu, f"{hw.gpu.vram_total_gb:.0f} GB VRAM" if hw.gpu.present else "sem GPU NVIDIA")):
            chip = QFrame()
            chip.setObjectName("Chip")
            cl = QHBoxLayout(chip)
            cl.setContentsMargins(10, 4, 12, 4)
            i = QLabel()
            i.setPixmap(icon(ic, P["green"] if ic == "target" else P["cyan"], 22).pixmap(22, 22))
            col = QVBoxLayout()
            col.setSpacing(0)
            a = QLabel(f"<b>{top}</b>")
            b = label(sub, "dim")
            col.addWidget(a)
            col.addWidget(b)
            cl.addWidget(i)
            cl.addLayout(col)
            l.addWidget(chip)
            self.tele_widgets.append(chip)
        self.m_cpu, self.m_ram, self.m_gpu, self.m_temp = (QLabel("CPU —"), QLabel("RAM —"), QLabel("GPU —"), QLabel("—"))
        mchip = QFrame()
        mchip.setObjectName("Chip")
        ml = QHBoxLayout(mchip)
        ml.setContentsMargins(12, 6, 12, 6)
        ml.setSpacing(14)
        for w in (self.m_cpu, self.m_ram, self.m_gpu, self.m_temp):
            w.setStyleSheet("font-weight:700;")
            ml.addWidget(w)
        l.addWidget(mchip)
        self.tele_widgets.append(mchip)
        self.turbo_label = QLabel("Modo Turbo")
        self.turbo_label.setStyleSheet("font-weight:700;")
        self.turbo = ToggleSwitch(self.ctx.settings.performance.turbo)
        self.turbo.setToolTip("Modo Turbo: usa mais threads, análises e partes de exportação em paralelo, sempre dentro dos limites de CPU/RAM/VRAM das Configurações.")
        self.turbo.toggled.connect(self._turbo)
        l.addWidget(self.turbo_label)
        l.addWidget(self.turbo)
        for w in self.tele_widgets:
            w.setVisible(self.ctx.settings.ui.show_telemetry)
        return bar

    def _sidebar(self) -> QFrame:
        sb = QFrame()
        sb.setObjectName("Sidebar")
        sb.setFixedWidth(218)
        l = QVBoxLayout(sb)
        l.setContentsMargins(12, 12, 12, 12)
        l.setSpacing(4)
        self.mascot_top = QLabel()
        pm = QPixmap(str(paths.resource_path("mascot", "mascot_top.png")))
        if not pm.isNull():
            self.mascot_top.setPixmap(pm.scaledToWidth(190, Qt.SmoothTransformation))
        self.mascot_top.setAlignment(Qt.AlignCenter)
        l.addWidget(self.mascot_top)
        t = QLabel("<div style='text-align:center'><span style='font-size:22px; font-weight:800'>AI AUTO</span><br>"
                   f"<span style='font-size:26px; font-weight:800; color:{P['cyan']}'>EDITOR</span><br>"
                   f"<span style='color:{P['muted']}'>Corte. Edite. Publique.</span></div>")
        t.setAlignment(Qt.AlignCenter)
        l.addWidget(t)
        l.addSpacing(10)
        self.nav_group = QButtonGroup(self)
        self.nav_btn: dict[str, QPushButton] = {}
        for key, text, ic in NAV:
            b = make_button("  " + text, ic, "nav", checkable=True, icon_size=20)
            b.clicked.connect(lambda _c=False, k=key: self.go(k))
            self.nav_group.addButton(b)
            self.nav_btn[key] = b
            l.addWidget(b)
        l.addStretch(1)
        self.mascot_bottom = QLabel()
        pm2 = QPixmap(str(paths.resource_path("mascot", "mascot_bottom.png")))
        if not pm2.isNull():
            self.mascot_bottom.setPixmap(pm2.scaledToWidth(150, Qt.SmoothTransformation))
        self.mascot_bottom.setAlignment(Qt.AlignCenter)
        l.addWidget(self.mascot_bottom)
        self.mascot_top.setVisible(self.ctx.settings.ui.show_mascot)
        self.mascot_bottom.setVisible(self.ctx.settings.ui.show_mascot)
        return sb

    def _status_bar(self) -> QFrame:
        sb = QFrame()
        sb.setObjectName("StatusBar")
        sb.setFixedHeight(54)
        l = QHBoxLayout(sb)
        l.setContentsMargins(16, 4, 16, 4)
        l.setSpacing(18)
        self.dot = QLabel("●")
        self.dot.setStyleSheet(f"color:{P['green']}; font-size:16px;")
        self.status_text = QLabel("Pronto para editar!")
        self.status_text.setStyleSheet("font-weight:700;")
        self.proj_label = QLabel("")
        self.info_label = QLabel("")
        self.disk = QLabel("")
        self.disk.setStyleSheet(f"color:{P['muted']};")
        for w in (self.dot, self.status_text):
            l.addWidget(w)
        l.addWidget(self.proj_label)
        l.addStretch(1)
        l.addWidget(self.info_label)
        l.addWidget(self.disk)
        self.b_save = make_button("Salvar Projeto", "save", "", icon_size=18)
        self.b_export = make_button("Exportar Vídeo", "rocket", "primary", icon_size=20)
        self.b_export.setMinimumHeight(40)
        self.b_save.clicked.connect(self.save_project)
        self.b_export.clicked.connect(lambda: self.go("export"))
        l.addWidget(self.b_save)
        l.addWidget(self.b_export)
        return sb

    def _global_shortcuts(self) -> None:
        sc = self.ctx.settings.shortcuts
        self._gsc = []
        for name, fn in (("save", self.save_project), ("save_as", self.save_project_as), ("open", self.open_project), ("import", self.import_media_dialog),
                         ("export", lambda: self.go("export"))):
            if sc.get(name):
                q = QShortcut(QKeySequence(sc[name]), self)
                q.setContext(Qt.ApplicationShortcut)
                q.activated.connect(fn)
                self._gsc.append(q)

    # ================================================================== navegação / estado
    def go(self, key: str) -> None:
        self.nav_btn[key].setChecked(True)
        self.stack.setCurrentWidget(self.pages[key])
        if key == "home":
            self.pages["home"].refresh_recent()
        elif key == "projects":
            self.pages["projects"].refresh()
        elif key == "models":
            self.pages["models"].refresh()
        elif key == "export":
            self.pages["export"].refresh()
        elif key == "library":
            self.pages["library"].panel.refresh()

    def on_navigate(self, target: str) -> None:
        if target in self.pages:
            self.go(target)
        elif target == "telemetry":
            for w in self.tele_widgets:
                w.setVisible(self.ctx.settings.ui.show_telemetry)
        elif target == "mascot":
            for w in (self.mascot_top, self.mascot_bottom):
                w.setVisible(self.ctx.settings.ui.show_mascot)
        elif target == "turbo":
            self.turbo.blockSignals(True)
            self.turbo.setChecked(self.ctx.settings.performance.turbo)
            self.turbo.blockSignals(False)
            self.pages["settings"]._prof()

    def _turbo(self, on: bool) -> None:
        self.ctx.settings.performance.turbo = on
        self.ctx.settings.save()
        self.ctx.refresh_profile()
        self.pages["settings"]._prof()
        self.sv.toast("ok", ("Modo Turbo ligado: " if on else "Modo Normal: ") + self.ctx.profile.describe())

    def on_telemetry(self, t) -> None:
        self.m_cpu.setText(f"CPU {pct(t.cpu_pct)}")
        self.m_ram.setText(f"RAM {pct(t.ram_pct)}")
        self.m_gpu.setText(f"GPU {pct(t.gpu_pct)}")
        self.m_temp.setText("—" if t.gpu_temp_c is None else f"{t.gpu_temp_c:.0f}°C")
        free = None

    def on_task(self, info) -> None:
        active = self.ctx.tasks.active()
        if active:
            a = active[0]
            self.dot.setStyleSheet(f"color:{P['yellow']}; font-size:16px;")
            self.status_text.setText(f"{a.name}… {a.progress:.0%}" if a.progress else f"{a.name}…")
        else:
            self.dot.setStyleSheet(f"color:{P['green']}; font-size:16px;")
            self.status_text.setText("Pronto para editar!")
        if info.state == "failed":
            self.sv.toast("err", f"{info.name}: {info.error}")

    def refresh_status(self) -> None:
        p = self.ctx.project
        ps = p.settings
        self.proj_label.setText(f"<span style='color:{P['muted']}'>Projeto:</span> {p.name}")
        dur = p.video_end_time()
        m, s = divmod(int(round(dur)), 60)
        self.info_label.setText(f"Duração: {m:02d}:{s:02d}  |  Resolução: {ps.height}p  |  FPS: {ps.fps:g}")
        try:
            from ai.catalog import disk_free_gb
            g = disk_free_gb()
            self.disk.setText(f"✔ Espaço: {g / 1024:.1f} TB livre" if g >= 1024 else f"✔ Espaço: {g:.0f} GB livres")
        except OSError:
            self.disk.setText("")
        self.setWindowTitle(f"{APP_NAME} — {p.name}{' *' if p.dirty else ''}")

    def _autosave_tick(self) -> None:
        if self.ctx.autosave_tick():
            self.status_text.setToolTip("Salvo automaticamente em segundo plano.")
        self.refresh_status()

    # ================================================================== projeto
    def _first_run(self) -> None:
        checks = self.ctx.system_check()
        crit = [c for c in checks if c.critical and not c.ok]
        if crit:
            SystemCheckDialog(checks, self).exec()
        if not self.ctx.settings.first_run_done:
            self.ctx.settings.first_run_done = True
            self.ctx.settings.save()
            self.sv.toast("info", "Bem-vindo! Importe um vídeo: a IA analisa e monta o primeiro corte sozinha.")

    def new_project(self) -> None:
        dlg = NewProjectDialog(self)
        if dlg.exec():
            self.ctx.save_project() if self.ctx.project.path else None
            name, ps = dlg.values()
            self.ctx.new_project(name, ps)
            self.go("edit")

    def open_project(self) -> None:
        name, _ = QFileDialog.getOpenFileName(self, "Abrir projeto", str(paths.projects_dir()), f"Projeto AI AUTO EDITOR (*{PROJECT_EXT})")
        if name:
            self.open_path(name)

    def open_path(self, path: str) -> None:
        try:
            if self.ctx.project.path:
                self.ctx.save_project()
            _p, warn = self.ctx.open_project(path)
            if warn:
                QMessageBox.information(self, "Projeto aberto", warn)
            self.go("edit")
        except AppError as exc:
            QMessageBox.critical(self, "Não consegui abrir o projeto", exc.message + ("\n\n" + exc.detail if exc.detail else ""))

    def open_backup(self, path: str) -> None:
        try:
            p, _w = self.ctx.io.load(path)
            p.path = ""                                                    # vira cópia: não sobrescreve o projeto atual
            p.name += " (backup)"
            self.ctx.set_project(p)
            self.ctx.save_project()
            self.go("edit")
        except AppError as exc:
            QMessageBox.critical(self, "Backup", exc.message)

    def save_project(self) -> None:
        try:
            out = self.ctx.save_project()
            self.sv.toast("ok", f"Projeto salvo: {out.name}")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Não consegui salvar", str(exc))
        self.refresh_status()

    def save_project_as(self) -> None:
        name, _ = QFileDialog.getSaveFileName(self, "Salvar projeto como", str(paths.projects_dir() / (self.ctx.project.name + PROJECT_EXT)), f"Projeto (*{PROJECT_EXT})")
        if name:
            if not name.endswith(PROJECT_EXT):
                name += PROJECT_EXT
            self.ctx.project.name = Path(name).stem
            self.ctx.save_project(name)
            self.sv.toast("ok", "Projeto salvo.")
            self.refresh_status()

    def import_media_dialog(self) -> None:
        self.go("edit")
        self.edit.media.choose_files()

    def import_video(self) -> None:
        self.go("edit")
        self.edit.media.choose_files()

    def auto_edit(self) -> None:
        """Atalho do Início: importa (se preciso), analisa e monta."""
        self.go("edit")
        if not self.ctx.project.media:
            self.edit.media.choose_files()
            return
        if not self.ctx.project.moments:
            vid = next((m for m in self.ctx.project.media.values() if m.kind == "video"), None)
            if vid:
                self.edit.moments.start_analysis(vid.id, then_generate=True)
        else:
            self.edit.set_mode("montage")
            self.edit.montage.generate("initial")

    # ================================================================== encerramento
    def closeEvent(self, e: QCloseEvent) -> None:  # noqa: N802
        busy = self.ctx.tasks.active()
        if busy and QMessageBox.question(self, "Tarefas em andamento",
                                         "Há tarefas em andamento (" + ", ".join(t.name for t in busy[:4]) + "). Cancelar, aguardar a limpeza e sair?") != QMessageBox.Yes:
            e.ignore()
            return
        try:
            # Cancele primeiro os workers: a prévia pode estar aguardando um lock PCM
            # que um desses workers mantém. Só então aguarde o encerramento da prévia.
            self.ctx.tasks.cancel_all()
            self.sv.begin_shutdown()
            self.preview.shutdown()
            self.ctx.settings.save()
            self.ctx.shutdown()
        finally:
            e.accept()
