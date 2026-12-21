"""Montagem automática: duração, estilo, ordem, foco, 'evitar partes já usadas', inventário de partes inéditas e os dois botões de geração."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QMessageBox, QProgressBar,
                               QScrollArea, QVBoxLayout, QWidget)

from ai.montage import format_duration
from analysis.moments import CATEGORY_LABELS
from history import intervals as iv
from ui.dialogs import HistoryDialog, ReuseDecisionDialog
from ui.theme import P
from ui.widgets import Card, Pill, label, make_button

DURATIONS = [("1 min", 60), ("3 min", 180), ("5 min", 300), ("10 min", 600), ("15 min", 900)]


class MontagePanel(QWidget):
    generated = Signal()

    def __init__(self, services, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv, self.ctx = services, services.ctx
        cfg = self.ctx.settings
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        host = QWidget()
        scroll.setWidget(host)
        outer.addWidget(scroll)
        lay = QVBoxLayout(host)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(10)
        # ---------------- duração
        c1 = Card("Duração do vídeo", "clock")
        row = QHBoxLayout()
        row.setSpacing(4)
        self.dgroup = QButtonGroup(self)
        self.dbtn = {}
        for text, sec in DURATIONS:
            b = make_button(text, "", "chip", checkable=True)
            b.setProperty("sec", sec)
            self.dgroup.addButton(b)
            self.dbtn[sec] = b
            row.addWidget(b)
        self.custom = make_button("Personalizada", "", "chip", checkable=True)
        self.dgroup.addButton(self.custom)
        row.addWidget(self.custom)
        c1.body.addLayout(row)
        crow = QHBoxLayout()
        self.minutes = QDoubleSpinBox()
        self.minutes.setRange(0.5, 180)
        self.minutes.setSingleStep(0.5)
        self.minutes.setSuffix(" min")
        crow.addWidget(label("Duração alvo:", "muted"))
        crow.addWidget(self.minutes)
        crow.addStretch(1)
        c1.body.addLayout(crow)
        lay.addWidget(c1)
        # ---------------- estilo
        c2 = Card("Ritmo e conteúdo", "sparkles")
        self.style = QComboBox()
        for k, t in (("dynamic", "Dinâmico — cortes curtos (3–10 s)"), ("balanced", "Equilibrado (4–15 s)"), ("cinematic", "Cinematográfico — cortes longos (7–24 s)")):
            self.style.addItem(t, k)
        self.order = QComboBox()
        for k, t in (("chronological", "Ordem do vídeo (mantém a história)"), ("rhythm", "Com ritmo (gancho no início, final forte)")):
            self.order.addItem(t, k)
        self.focus = QComboBox()
        for k, t in (("balanced", "Equilibrado"), ("action", "Mais ação"), ("speech", "Mais falas"), ("humor", "Mais humor")):
            self.focus.addItem(t, k)
        for t, w in (("Estilo de corte", self.style), ("Ordem", self.order), ("Foco", self.focus)):
            c2.body.addWidget(label(t, "muted"))
            c2.body.addWidget(w)
        lay.addWidget(c2)
        # ---------------- partes inéditas
        c3 = Card("Partes inéditas", "target")
        self.avoid = QCheckBox("Evitar partes já utilizadas em vídeos exportados")
        self.avoid.setToolTip("Compara intervalos com tolerância e sobreposição: deslocar o corte alguns segundos não engana.")
        self.reuse = QCheckBox("Se faltar material inédito, permitir reutilizar sem perguntar")
        self.reuse.setToolTip("Desligado (recomendado): o programa avisa quanto há de inédito e deixa VOCÊ decidir.")
        self.session = QCheckBox("Não repetir o que já apareceu em montagens geradas nesta sessão")
        for w in (self.avoid, self.reuse, self.session):
            c3.body.addWidget(w)
        self.inv_box = QVBoxLayout()
        c3.body.addLayout(self.inv_box)
        self.fresh = label("", "muted", wrap=True)
        c3.body.addWidget(self.fresh)
        self.b_hist = make_button("Histórico de montagens exportadas…", "clock", "flat")
        c3.body.addWidget(self.b_hist)
        lay.addWidget(c3)
        # ---------------- gerar
        self.b_gen = make_button("GERAR MONTAGEM COM IA", "sparkles", "primary", icon_size=20)
        self.b_new = make_button("GERAR NOVO VÍDEO — PARTES INÉDITAS", "refresh", "primary", icon_size=20)
        self.b_gen.setMinimumHeight(44)
        self.b_new.setMinimumHeight(44)
        lay.addWidget(self.b_gen)
        lay.addWidget(self.b_new)
        self.summary = Card("Última geração", "layers")
        self.sum_text = label("Nenhuma montagem gerada ainda.", "muted", wrap=True)
        self.summary.body.addWidget(self.sum_text)
        lay.addWidget(self.summary)
        lay.addStretch(1)
        self.load_settings()
        # ---------------- ligações
        self.dgroup.buttonClicked.connect(self._duration_clicked)
        self.minutes.valueChanged.connect(self._minutes)
        for w in (self.style, self.order, self.focus):
            w.currentIndexChanged.connect(self._save)
        for w in (self.avoid, self.reuse, self.session):
            w.toggled.connect(self._save)
        self.b_gen.clicked.connect(lambda: self.generate("initial"))
        self.b_new.clicked.connect(lambda: self.generate("new_parts"))
        self.b_hist.clicked.connect(lambda: (HistoryDialog(self.ctx, self).exec(), self.refresh_inventory()))

    # ------------------------------------------------------------------ configurações
    def load_settings(self) -> None:
        cfg = self.ctx.settings
        self._loading = True
        t = cfg.montage.target_seconds
        hit = self.dbtn.get(int(t))
        (hit or self.custom).setChecked(True)
        self.minutes.setValue(t / 60.0)
        self.style.setCurrentIndex(max(0, self.style.findData(cfg.montage.style)))
        self.order.setCurrentIndex(max(0, self.order.findData(cfg.montage.order)))
        self.focus.setCurrentIndex(max(0, self.focus.findData(cfg.ai.focus)))
        self.avoid.setChecked(cfg.montage.avoid_used)
        self.reuse.setChecked(cfg.montage.allow_reuse_if_short)
        self.session.setChecked(cfg.montage.avoid_session_repeats)
        self._loading = False

    def _duration_clicked(self, b) -> None:
        sec = b.property("sec")
        if sec:
            self.minutes.setValue(sec / 60.0)

    def _minutes(self, v: float) -> None:
        if self._loading:
            return
        sec = int(round(v * 60))
        (self.dbtn.get(sec) or self.custom).setChecked(True)
        self._save()

    def _save(self) -> None:
        if self._loading:
            return
        c = self.ctx.settings
        c.montage.target_seconds = float(round(self.minutes.value() * 60))
        c.montage.style, c.montage.order = self.style.currentData(), self.order.currentData()
        c.ai.focus = self.focus.currentData()
        c.montage.avoid_used, c.montage.allow_reuse_if_short, c.montage.avoid_session_repeats = self.avoid.isChecked(), self.reuse.isChecked(), self.session.isChecked()
        c.save()

    # ------------------------------------------------------------------ inventário de partes inéditas
    def refresh_inventory(self) -> None:
        while self.inv_box.count():
            w = self.inv_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        ctx = self.ctx
        inv = ctx.inventory()
        for mid, av in inv.items():
            m = ctx.project.media[mid]
            tot = max(m.duration, 1.0)
            box = QWidget()
            l = QVBoxLayout(box)
            l.setContentsMargins(0, 2, 0, 2)
            l.setSpacing(2)
            l.addWidget(label(f"{m.name}", "dim"))
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(int(av["used_ratio"] * 1000))
            bar.setTextVisible(False)
            bar.setFixedHeight(8)
            l.addWidget(bar)
            l.addWidget(label(f"usado {format_duration(av['used_seconds'])} ({av['used_ratio']:.0%}) · inédito {format_duration(av['free_seconds'])}", "dim"))
            self.inv_box.addWidget(box)
        # material inédito COM BOA NOTA (o que a IA realmente usaria)
        cfg, p = ctx.settings.montage, ctx.project
        free = 0.0
        for m in p.media.values():
            if m.kind != "video":
                continue
            used = iv.merge(ctx.history.used_intervals(m.fingerprint))
            segs = []
            for mo in p.moments.values():
                if mo.media_id == m.id and mo.score >= cfg.min_score and mo.user_status != "discarded":
                    segs += iv.free_parts((mo.start, mo.end), used, cfg.overlap_tolerance_s)
            free += iv.total_length(iv.merge(segs))
        self.fresh.setText(f"Material inédito com boa nota disponível: {format_duration(free)}." if p.moments else "Analise um vídeo para ver quanto material inédito existe.")

    # ------------------------------------------------------------------ gerar
    def generate(self, mode: str, allow_reuse: bool = False, silent: bool = False) -> None:
        ctx, target = self.ctx, self.ctx.project
        if not target.moments:
            QMessageBox.information(self, "Analise um vídeo primeiro", "Ainda não há momentos analisados. Importe um vídeo e use “Analisar” (ou aguarde a análise automática).")
            return
        self._save()
        # O worker recebe uma cópia profunda: não lê o modelo enquanto a timeline o modifica.
        revision = target.revision
        snapshot = type(target).from_dict(target.to_dict())
        opts = ctx.montage_options(mode, allow_reuse=allow_reuse,
                                   seed=target.montage.generation + 1 if mode == "new_parts" else 0)

        def done(plan):
            if ctx.project is not target or target.revision != revision:
                self.sv.toast("warn", "A montagem foi descartada porque o projeto mudou durante o cálculo. Gere novamente.")
                return
            if plan.needs_decision and not allow_reuse:
                dlg = ReuseDecisionDialog(plan, self)
                if not dlg.exec():
                    return
                if dlg.choice == "reuse":
                    return self.generate(mode, True, silent)
            if not plan.segments:
                QMessageBox.information(self, "Sem material", "Não encontrei partes que atendam às regras atuais. " + " ".join(plan.notes))
                return
            ctx.apply_montage(plan)
            st = plan.stats()
            cats = ", ".join(f"{CATEGORY_LABELS.get(k, k)} {n}" for k, n in sorted(st["by_category"].items(), key=lambda kv: -kv[1])[:4])
            self.sum_text.setText(f"{st['count']} cortes · {format_duration(plan.total_seconds)} (pedido {format_duration(plan.target_seconds)}) · média {st['avg_clip']:.1f}s por corte\n{cats}"
                                  + (f"\n{st['reused']} corte(s) reutilizado(s) — marcados na timeline" if st["reused"] else "")
                                  + ("\n" + "\n".join(plan.notes) if plan.notes else ""))
            self.sv.toast("ok", f"Montagem pronta: {st['count']} cortes, {format_duration(plan.total_seconds)}.")
            for note in plan.notes:
                self.sv.toast("warn", note)
            self.refresh_inventory()
            self.generated.emit()

        self.sv.run("Gerando montagem com IA", lambda tok, pg: ctx.plan_worker(opts, snapshot, tok),
                    done, lambda msg: self.sv.toast("err", f"Falha ao gerar montagem: {msg}"), group="montage")
