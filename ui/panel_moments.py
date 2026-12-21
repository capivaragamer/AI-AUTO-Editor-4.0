"""Painel 'Análise de Momentos' (como na referência): anel de progresso, contagens por grupo e a lista COMPLETA de momentos.
A nota da IA é uma recomendação: todos os momentos ficam acessíveis e podem ser colocados na montagem à mão."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QMessageBox,
                               QProgressBar, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from analysis.moments import CATEGORY_LABELS, PANEL_GROUPS, PANEL_LABELS, RELEVANCE_LABELS
from app.tasks import TaskInfo
from history import intervals as iv
from timeline.geometry import fmt_time
from ui.theme import P
from ui.widgets import Card, ProgressRing, StatRow, add_action, label, make_button

GROUP_STYLE = {"acao": ("bolt", P["red"]), "fala": ("wave", P["green"]), "humor": ("star", P["orange"]), "eventos": ("sparkles", P["purple"]),
               "outros": ("layers", P["cyan"])}
REL_COLOR = {"alta": P["green"], "media": P["cyan"], "menor": P["yellow"], "baixa": P["orange"], "descartavel": P["dim"]}
REL_FILTERS = ["Todas as relevâncias", "Relevantes", "Relevância média ou mais", "Menos relevantes", "Baixa / descartável",
               "Ainda inéditos (não exportados)", "Já usados em vídeo exportado", "Na montagem atual", "Fixados por você", "Descartados"]


class MomentsPanel(QWidget):
    addMoments = Signal(list)
    previewMoment = Signal(str)
    analyzeRequested = Signal(str)

    def __init__(self, services, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv, self.ctx = services, services.ctx
        self._task: TaskInfo | None = None
        self._queue: list[tuple] = []                    # análises na fila (importou vários vídeos de uma vez)
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)
        # ------------------------------------------------ cartão de progresso
        self.card = Card()
        row = QHBoxLayout()
        self.ring = ProgressRing(92)
        row.addWidget(self.ring)
        col = QVBoxLayout()
        self.title = label("Nenhum vídeo analisado", name="Heading")
        self.title.setStyleSheet("font-size:16px; font-weight:700;")
        self.sub = label("Importe um vídeo: a IA procura ação, falas, humor e eventos — mesmo sem ninguém falando.", "muted", wrap=True)
        col.addWidget(self.title)
        col.addWidget(self.sub)
        row.addLayout(col, 1)
        self.card.body.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.card.body.addWidget(self.bar)
        brow = QHBoxLayout()
        self.pick = QComboBox()
        self.pick.setToolTip("Vídeo para analisar")
        self.b_analyze = make_button("Analisar", "target", "primary", "Analisa o vídeo escolhido (usa a análise guardada se nada mudou)")
        self.b_force = make_button("", "refresh", "flat", "Reanalisar do zero (ignora a análise guardada)")
        self.b_cancel = make_button("Cancelar", "x", "", "Cancela a análise em andamento")
        self.b_cancel.hide()
        brow.addWidget(self.pick, 1)
        brow.addWidget(self.b_analyze)
        brow.addWidget(self.b_force)
        brow.addWidget(self.b_cancel)
        self.card.body.addLayout(brow)
        root.addWidget(self.card)
        # ------------------------------------------------ contagens por grupo
        self.stats: dict[str, StatRow] = {}
        sc = Card()
        for key, (ic, col_) in GROUP_STYLE.items():
            r = StatRow(ic, col_, PANEL_LABELS[key])
            self.stats[key] = r
            sc.body.addWidget(r)
        self.expand = make_button("Ver Resultados da Análise", "chev_down", "flat")
        sc.body.addWidget(self.expand)
        root.addWidget(sc)
        # ------------------------------------------------ resultados
        self.results = QWidget()
        rl = QVBoxLayout(self.results)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(6)
        chips = QHBoxLayout()
        chips.setSpacing(4)
        self.cgroup = QButtonGroup(self)
        self.cbtn: dict[str, QPushButton] = {}
        for key, text in (("", "Todos"), ("acao", "Ação"), ("fala", "Falas"), ("humor", "Humor"), ("eventos", "Eventos"), ("outros", "Outros")):
            b = make_button(text, "", "chip", checkable=True)
            self.cgroup.addButton(b)
            self.cbtn[key] = b
            chips.addWidget(b)
        self.cbtn[""].setChecked(True)
        chips.addStretch(1)
        rl.addLayout(chips)
        frow = QHBoxLayout()
        self.rel = QComboBox()
        self.rel.addItems(REL_FILTERS)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar no motivo/fala…")
        self.search.setClearButtonEnabled(True)
        self.sort = QComboBox()
        self.sort.addItems(["Maior nota", "Ordem no vídeo", "Maior duração"])
        frow.addWidget(self.rel, 1)
        frow.addWidget(self.sort)
        rl.addLayout(frow)
        rl.addWidget(self.search)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Nota", "Início", "Dur.", "Categoria", "Motivo / estado"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        rl.addWidget(self.table, 1)
        self.count = label("", "dim")
        rl.addWidget(self.count)
        arow = QHBoxLayout()
        self.b_add = make_button("Adicionar à timeline", "plus", "primary", "Coloca os momentos selecionados na faixa principal, a partir do cursor")
        self.b_pin = make_button("", "pin", "", "Fixar: a IA nunca troca este momento nas próximas montagens")
        self.b_drop = make_button("", "trash", "", "Descartar: a IA não usa este momento (você ainda pode inseri-lo à mão)")
        self.b_prev = make_button("", "play", "", "Pré-visualizar o momento (monitor do vídeo original)")
        for b in (self.b_add, self.b_pin, self.b_drop, self.b_prev):
            arow.addWidget(b, 1 if b is self.b_add else 0)
        rl.addLayout(arow)
        self.results.setVisible(False)
        root.addWidget(self.results, 1)
        root.addStretch(0)
        # ------------------------------------------------ ligações
        self.expand.clicked.connect(self._toggle)
        self.b_analyze.clicked.connect(lambda: self._analyze(False))
        self.b_force.clicked.connect(lambda: self._analyze(True))
        self.b_cancel.clicked.connect(self._cancel)
        for w in (self.rel, self.sort):
            w.currentIndexChanged.connect(self.refresh)
        self.search.textChanged.connect(self.refresh)
        self.cgroup.buttonClicked.connect(lambda _b: self.refresh())
        self.table.itemDoubleClicked.connect(lambda _i: self._preview())
        self.table.customContextMenuRequested.connect(self._menu)
        self.b_add.clicked.connect(lambda: self.addMoments.emit(self.selected_ids()))
        self.b_pin.clicked.connect(lambda: self._set_status("pinned"))
        self.b_drop.clicked.connect(lambda: self._set_status("discarded"))
        self.b_prev.clicked.connect(self._preview)
        services.bridge.taskChanged.connect(self._task_changed)
        services.bridge.projectChanged.connect(self._project_changed)
        self.refresh_media()

    # ------------------------------------------------------------------ vídeos e análise
    def _project_changed(self, change) -> None:
        # projectChanged também carrega ChangeSets de edição; None significa troca de projeto.
        if change is not None:
            return
        if self._task is not None:
            self.ctx.tasks.cancel(self._task.id)
        self._task = None
        self._queue.clear()
        self.b_cancel.hide()
        self.title.setText("Projeto alterado")
        self.sub.setText("Selecione um vídeo para analisar neste projeto.")
        self.refresh_media()

    def refresh_media(self) -> None:
        cur = self.pick.currentData()
        self.pick.blockSignals(True)
        self.pick.clear()
        for m in self.ctx.project.media.values():
            if m.kind == "video":
                done = " ✓" if m.id in self.ctx.project.analyses else ""
                self.pick.addItem(f"{m.name}{done}", m.id)
        idx = self.pick.findData(cur)
        self.pick.setCurrentIndex(idx if idx >= 0 else 0)
        self.pick.blockSignals(False)
        self.b_analyze.setEnabled(self.pick.count() > 0 and self._task is None)
        self.b_force.setEnabled(self.b_analyze.isEnabled())

    def _analyze(self, force: bool) -> None:
        mid = self.pick.currentData()
        if mid:
            self.start_analysis(mid, force)

    def start_analysis(self, media_id: str, force: bool = False, then_generate: bool = False) -> None:
        ctx, target = self.ctx, self.ctx.project
        m = target.media.get(media_id)
        if not m:
            return
        if self._task is not None:
            if all(q[0] != media_id for q in self._queue):
                self._queue.append((media_id, force, then_generate))
                self.sv.toast("info", f"“{m.name}” entrou na fila de análise ({len(self._queue)} esperando).")
            return
        self.title.setText("Analisando Vídeo…")
        self.sub.setText("Identificando momentos interessantes (ação, falas, humor e eventos)")
        self.ring.set_value(0.0)
        self.bar.setValue(0)
        self.b_cancel.show()
        self.b_analyze.setEnabled(False)
        self.b_force.setEnabled(False)
        def done(report):
            if ctx.project is not target:
                return
            self._done(media_id, report, then_generate, target)

        def failed(message):
            if ctx.project is target:
                self._failed(message)

        info = self.sv.run(f"Analisando {m.name}", lambda tok, pg: ctx.analyze_worker(m, tok, pg, use_cache=not force),
                           done, failed, group="analysis")
        self._task = info

    def _task_changed(self, info: TaskInfo) -> None:
        if self._task is not None and info.id == self._task.id and info.active:
            self.ring.set_value(info.progress)
            self.bar.setValue(int(info.progress * 1000))
            if info.message:
                self.sub.setText(info.message)

    def _cancel(self) -> None:
        if self._task is not None:
            self.ctx.tasks.cancel(self._task.id)
            self._reset("Análise cancelada.")

    def _failed(self, msg: str) -> None:
        self._reset("A análise falhou.")
        QMessageBox.warning(self, "Não consegui analisar este vídeo", msg)

    def _reset(self, text: str) -> None:
        self._task = None
        self.b_cancel.hide()
        self.title.setText(text)
        self.refresh_media()
        self._next_in_queue()

    def _next_in_queue(self) -> None:
        while self._queue and self._task is None:
            mid, force, gen = self._queue.pop(0)
            if mid in self.ctx.project.media:
                self.start_analysis(mid, force, gen)

    def _done(self, media_id: str, report, then_generate: bool, target=None) -> None:
        if target is not None and self.ctx.project is not target:
            return
        self._task = None
        self.b_cancel.hide()
        self.ctx.apply_analysis(media_id, report)
        n = len(report.moments)
        good = sum(1 for m in report.moments if m.score >= 60)
        self.ring.set_value(1.0)
        self.bar.setValue(1000)
        self.title.setText("Análise concluída")
        cached = " (análise guardada)" if report.cached.get("features") else ""
        self.sub.setText(f"{n} momentos encontrados, {good} com boa nota{cached}. Fala: " +
                         {"whisper": f"transcrita ({report.speech.model})", "energy": "detectada por energia (sem texto)", "none": "nenhuma"}.get(report.speech.source, "—"))
        self.refresh_media()
        self.refresh()
        self.sv.momentsChanged.emit()
        for w in report.warnings:
            self.sv.toast("warn", w)
        if not self._queue and (then_generate or (self.ctx.settings.montage.auto_generate and not self.ctx.project.clips_on("V1"))):
            self.sv.navigate.emit("auto_generate")
        self._next_in_queue()

    # ------------------------------------------------------------------ lista
    def _toggle(self) -> None:
        on = not self.results.isVisible()
        self.results.setVisible(on)
        self.expand.setText("Ocultar resultados" if on else "Ver Resultados da Análise")
        if on:
            self.refresh()

    def refresh(self) -> None:
        ctx = self.ctx
        p = ctx.project
        stats = {k: 0 for k in self.stats}
        for m in p.moments.values():
            stats[PANEL_GROUPS[m.category]] += 1
        for k, r in self.stats.items():
            r.set_count(stats[k])
        if not self.results.isVisible():
            return
        tol, ratio = ctx.settings.montage.overlap_tolerance_s, ctx.settings.montage.overlap_ratio
        used_fp = {m.fingerprint: iv.merge(ctx.history.used_intervals(m.fingerprint)) for m in p.media.values() if m.fingerprint}
        in_timeline = {c.moment_id for c in p.clips.values() if c.moment_id}
        grp = next((k for k, b in self.cbtn.items() if b.isChecked()), "")
        relf = self.rel.currentIndex()
        q = self.search.text().strip().lower()
        rows = []
        for m in p.moments.values():
            mr = p.media.get(m.media_id)
            if not mr:
                continue
            rel = m.effective_relevance
            exported = iv.is_reused((m.start, m.end), used_fp.get(mr.fingerprint, []), tol, ratio)
            if grp and PANEL_GROUPS[m.category] != grp:
                continue
            if relf == 1 and rel != "alta" or relf == 2 and rel not in ("alta", "media") or relf == 3 and rel != "menor" or \
               relf == 4 and rel not in ("baixa", "descartavel") or relf == 5 and exported or relf == 6 and not exported or \
               relf == 7 and m.id not in in_timeline or relf == 8 and m.user_status != "pinned" or relf == 9 and m.user_status != "discarded":
                continue
            if q and q not in (m.reason + " " + m.transcript + " " + m.event_type).lower():
                continue
            rows.append((m, mr, exported, m.id in in_timeline))
        key = {0: lambda r: -r[0].score, 1: lambda r: (r[1].added, r[0].start), 2: lambda r: -r[0].duration}[self.sort.currentIndex()]
        rows.sort(key=key)
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for i, (m, mr, exported, in_tl) in enumerate(rows):
            flags = [t for t, on in (("na montagem", in_tl), ("já usado em vídeo exportado", exported), ("fixado", m.user_status == "pinned"),
                                     ("descartado", m.user_status == "discarded")) if on]
            cells = [f"{m.score:.0f}", fmt_time(m.start, mr.fps or 30), f"{m.duration:.0f}s", CATEGORY_LABELS[m.category],
                     m.reason + (f"   [{', '.join(flags)}]" if flags else "")]
            tip = (f"{RELEVANCE_LABELS[m.effective_relevance]} · confiança {m.confidence:.0%}\n{m.event_type}\n\n"
                   + "\n".join("♪ " + x for x in m.audio_evidence) + ("\n" if m.audio_evidence else "")
                   + "\n".join("▣ " + x for x in m.visual_evidence) + ("\n" if m.visual_evidence else "")
                   + "\n".join("“ " + x for x in m.speech_evidence)).strip()
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setToolTip(tip)
                if c == 0:
                    it.setData(Qt.UserRole, m.id)
                    it.setForeground(QColor(REL_COLOR[m.effective_relevance]))
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                elif exported or m.user_status == "discarded":
                    it.setForeground(QColor(P["dim"]))
                self.table.setItem(i, c, it)
        self.count.setText(f"{len(rows)} de {len(p.moments)} momentos · a nota é uma recomendação: qualquer momento pode ser usado")

    def selected_ids(self) -> list[str]:
        ids = []
        for r in sorted({i.row() for i in self.table.selectedItems()}):
            it = self.table.item(r, 0)
            if it:
                ids.append(it.data(Qt.UserRole))
        return ids

    def _preview(self) -> None:
        ids = self.selected_ids()
        if ids:
            self.previewMoment.emit(ids[0])

    def _set_status(self, status: str) -> None:
        ids = self.selected_ids()
        if not ids:
            return
        p = self.ctx.project
        with p.transaction("Marcar momento"):
            for i in ids:
                m = p.moments[i]
                p.update_moment(i, user_status="" if m.user_status == status else status)
        self.refresh()
        self.sv.momentsChanged.emit()

    def _menu(self, pos) -> None:
        ids = self.selected_ids()
        if not ids:
            return
        m = QMenu(self)
        add_action(m, "Pré-visualizar", self._preview)
        add_action(m, "Adicionar à timeline", lambda: self.addMoments.emit(ids))
        add_action(m, "Fixar / desafixar", lambda: self._set_status("pinned"))
        add_action(m, "Descartar / restaurar", lambda: self._set_status("discarded"))
        sub = m.addMenu("Reclassificar relevância")
        for key, text in RELEVANCE_LABELS.items():
            add_action(sub, text, lambda k=key: self._set_rel(ids, k))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _set_rel(self, ids: list[str], rel: str) -> None:
        p = self.ctx.project
        with p.transaction("Reclassificar momento"):
            for i in ids:
                p.update_moment(i, user_relevance=rel)
        self.refresh()
