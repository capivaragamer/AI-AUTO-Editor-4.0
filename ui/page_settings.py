"""Configurações. Todo controle grava na hora (settings.json) e, quando preciso, reaplica o perfil de desempenho."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices, QKeySequence
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QKeySequenceEdit, QLabel, QLineEdit,
                               QListWidget, QMessageBox, QScrollArea, QSpinBox, QStackedWidget, QVBoxLayout, QWidget)

from app import paths
from app.settings import DEFAULT_SHORTCUTS
from cache.manager import KINDS
from hardware.detect import reset_detection
from media import ffmpeg_tools as ff
from ui.widgets import Card, ToggleSwitch, label, make_button

SHORTCUT_LABELS = {
    "play_pause": "Reproduzir / pausar", "split": "Dividir no cursor", "delete": "Excluir clipe", "duplicate": "Duplicar clipe", "undo": "Desfazer",
    "redo": "Refazer", "zoom_in": "Zoom +", "zoom_out": "Zoom −", "save": "Salvar projeto", "save_as": "Salvar como", "open": "Abrir projeto",
    "import": "Importar mídia", "export": "Exportar", "select_all": "Selecionar tudo", "frame_back": "Voltar 1 quadro", "frame_fwd": "Avançar 1 quadro",
    "second_back": "Voltar 1 segundo", "second_fwd": "Avançar 1 segundo", "go_start": "Ir ao início", "go_end": "Ir ao fim", "toggle_snap": "Liga/desliga snap",
    "zoom_fit": "Zoom: ajustar à janela", "next_cut": "Próximo corte", "prev_cut": "Corte anterior"}


class SettingsPage(QWidget):
    def __init__(self, services, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.sv, self.ctx = services, services.ctx
        self.cfg = self.ctx.settings
        root = QHBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 12)
        self.nav = QListWidget()
        self.nav.setFixedWidth(190)
        self.stack = QStackedWidget()
        root.addWidget(self.nav)
        root.addWidget(self.stack, 1)
        for name, builder in (("Interface", self._ui), ("Desempenho", self._perf), ("Inteligência artificial", self._ai), ("Áudio", self._audio),
                              ("Exportação", self._export), ("Cache", self._cache), ("Proxy", self._proxy), ("Hardware", self._hw),
                              ("Atalhos", self._shortcuts), ("Pastas", self._folders), ("Autosave e backup", self._autosave)):
            self.nav.addItem(name)
            page = QScrollArea()
            page.setWidgetResizable(True)
            host = QWidget()
            page.setWidget(host)
            v = QVBoxLayout(host)
            v.setContentsMargins(8, 4, 8, 12)
            v.setSpacing(12)
            builder(v)
            v.addStretch(1)
            self.stack.addWidget(page)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)

    # ------------------------------------------------------------------ helpers de ligação
    def _save(self, refresh: bool = False) -> None:
        self.cfg.save()
        if refresh:
            self.ctx.refresh_profile()

    def check(self, form, text, obj, attr, refresh=False, after=None):
        w = QCheckBox()
        w.setChecked(bool(getattr(obj, attr)))
        w.toggled.connect(lambda on: (setattr(obj, attr, on), self._save(refresh), after() if after else None))
        form.addRow(text, w)
        return w

    def spin(self, form, text, obj, attr, lo, hi, step=1, decimals=0, suffix="", refresh=False):
        w = QDoubleSpinBox() if decimals else QSpinBox()
        w.setRange(lo, hi)
        w.setSingleStep(step)
        if decimals:
            w.setDecimals(decimals)
        if suffix:
            w.setSuffix(suffix)
        w.setValue(getattr(obj, attr))
        w.valueChanged.connect(lambda v: (setattr(obj, attr, type(getattr(obj, attr))(v)), self._save(refresh)))
        form.addRow(text, w)
        return w

    def combo(self, form, text, obj, attr, options, refresh=False):
        w = QComboBox()
        for data, t in options:
            w.addItem(t, data)
        w.setCurrentIndex(max(0, w.findData(getattr(obj, attr))))
        w.currentIndexChanged.connect(lambda _i: (setattr(obj, attr, w.currentData()), self._save(refresh)))
        form.addRow(text, w)
        return w

    def line(self, form, text, obj, attr, refresh=False, browse=False):
        w = QLineEdit(str(getattr(obj, attr)))
        row = QHBoxLayout()
        row.addWidget(w, 1)
        w.editingFinished.connect(lambda: (setattr(obj, attr, w.text().strip()), self._save(refresh)))
        if browse:
            b = make_button("…", "", "flat")
            b.clicked.connect(lambda: (lambda d: (w.setText(d), setattr(obj, attr, d), self._save(refresh)) if d else None)(QFileDialog.getExistingDirectory(self, "Escolher pasta", w.text() or str(Path.home()))))
            row.addWidget(b)
        host = QWidget()
        host.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        form.addRow(text, host)
        return w

    def section(self, v: QVBoxLayout, title: str, icon: str = "gear") -> QFormLayout:
        c = Card(title, icon)
        f = QFormLayout()
        f.setLabelAlignment(Qt.AlignLeft)
        f.setHorizontalSpacing(18)
        c.body.addLayout(f)
        v.addWidget(c)
        return f

    # ------------------------------------------------------------------ seções
    def _ui(self, v) -> None:
        f = self.section(v, "Interface")
        f.addRow("Idioma", label("Português (Brasil) — outros idiomas ainda não estão disponíveis", "muted"))
        self.combo(f, "Tamanho da interface", self.cfg.ui, "ui_scale", [(0.9, "Compacta (90%)"), (1.0, "Padrão (100%)"), (1.15, "Grande (115%)"), (1.3, "Muito grande (130%)")])
        f.addRow("", label("O tamanho muda ao reiniciar o programa.", "dim"))
        self.check(f, "Animações", self.cfg.ui, "animations")
        self.check(f, "Dicas ao passar o mouse", self.cfg.ui, "tooltips")
        self.check(f, "Mostrar telemetria na barra superior", self.cfg.ui, "show_telemetry", after=lambda: self.sv.navigate.emit("telemetry"))
        self.check(f, "Mostrar o mascote na barra lateral", self.cfg.ui, "show_mascot", after=lambda: self.sv.navigate.emit("mascot"))
        self.spin(f, "Altura das faixas da timeline", self.cfg.ui, "timeline_lane_height", 30, 120, 2, suffix=" px")

    def _perf(self, v) -> None:
        f = self.section(v, "Desempenho e Modo Turbo", "bolt")
        self.turbo = self.check(f, "Modo Turbo", self.cfg.performance, "turbo", True, after=lambda: self.sv.navigate.emit("turbo"))
        self.prof = label("", "dim", wrap=True)
        f.addRow("", self.prof)
        self.spin(f, "Limite de CPU nas tarefas pesadas", self.cfg.performance, "max_cpu_percent", 30, 100, 5, suffix=" %", refresh=True)
        self.spin(f, "Limite de RAM", self.cfg.performance, "max_ram_gb", 2, 128, 1, 1, " GB", True)
        self.spin(f, "Limite de VRAM para a IA", self.cfg.performance, "max_vram_gb", 1, 48, 0.5, 1, " GB", True)
        self.spin(f, "Análises paralelas (0 = automático)", self.cfg.performance, "analysis_workers", 0, 16, 1, refresh=True)
        self.check(f, "Decodificar por hardware (NVDEC) quando possível", self.cfg.performance, "decode_hwaccel", True)
        self.check(f, "Tarefas pesadas com prioridade baixa (o PC continua utilizável)", self.cfg.performance, "background_priority", True)
        f.addRow("", label("O Turbo só usa mais recursos onde ajuda (threads do FFmpeg, análises e partes de exportação em paralelo) e respeita estes limites: "
                           "se o computador passar do limite, as tarefas desaceleram sozinhas.", "dim", wrap=True))
        self._prof()

    def _prof(self) -> None:
        self.prof.setText("Perfil atual — " + self.ctx.profile.describe())

    def _ai(self, v) -> None:
        a = self.cfg.ai
        f = self.section(v, "Transcrição (Faster-Whisper)", "wave")
        self.check(f, "Transcrever as falas", a, "whisper_enabled")
        self.combo(f, "Modelo", a, "whisper_model", [("auto", "Automático (conforme a VRAM)"), ("tiny", "tiny"), ("base", "base"), ("small", "small"), ("medium", "medium"),
                                                     ("large-v3-turbo", "large-v3-turbo"), ("large-v3", "large-v3")], True)
        self.line(f, "Idioma das falas", a, "whisper_language")
        g = self.section(v, "IA de contexto (Ollama)", "sparkles")
        self.check(g, "Usar o Ollama para entender o contexto", a, "use_ollama")
        self.line(g, "Endereço", a, "ollama_url", True)
        self.line(g, "Modelo", a, "ollama_model", True)
        self.line(g, "Modelo visual Instruct (opcional)", a, "ollama_vision_model", True)
        self.line(g, "Modelo Thinking (opcional)", a, "ollama_thinking_model", True)
        g.addRow("", label("Ative Qwen3-VL na aba Modelos. A revisão visual é uma segunda passada, sob demanda; na RTX 3070 de 8 GB pode exigir descarregamento parcial para RAM.", "dim", wrap=True))
        h = self.section(v, "Análise e montagem", "target")
        self.spin(h, "Sensibilidade da ação", a, "action_sensitivity", 0, 100, 5, suffix=" /100")
        self.combo(h, "Foco", a, "focus", [("balanced", "Equilibrado"), ("action", "Mais ação"), ("speech", "Mais falas"), ("humor", "Mais humor")])
        self.check(h, "Usar BEATs para separar música, fala, tiros e explosões (opcional)", a, "beats_enabled")
        self.check(h, "Usar Silero VAD para detectar fala (opcional)", a, "silero_vad_enabled")
        self.check(h, "Usar PySceneDetect AdaptiveDetector para cortes (opcional)", a, "scene_detector_enabled")
        self.check(h, "Usar YOLO11x + ByteTrack para rastrear aviões e veículos (opcional)", a, "yolo_enabled")
        self.check(h, "Analisar sozinho ao importar um vídeo", a, "auto_analyze")
        self.check(h, "Gerar a montagem sozinho quando a análise terminar (timeline vazia)", self.cfg.montage, "auto_generate")
        h.addRow("", label("BEATs exige o modelo baixado na aba Modelos. Silero VAD, BEATs, PySceneDetect e YOLO11x usam as dependências instaladas por INSTALAR_IA_GPU.bat. YOLO roda antes do Qwen para liberar VRAM. Sem eles, a análise tradicional continua funcionando.", "dim", wrap=True))
        h.addRow("", label("Mudar a sensibilidade refaz só a fusão dos sinais (a análise guardada é reaproveitada).", "dim", wrap=True))

    def _audio(self, v) -> None:
        a = self.cfg.audio
        f = self.section(v, "Áudio", "music")
        f.addRow("Taxa de amostragem", label("48 kHz (fixa: o áudio original é preservado sem reamostrar sem necessidade)", "muted"))
        self.check(f, "Ducking da música sob a voz", a, "ducking_enabled", after=lambda: self.sv.audioSettingsChanged.emit())
        self.spin(f, "Redução do ducking", a, "ducking_db", -24, -3, 0.5, 1, " dB")
        self.spin(f, "Volume padrão da música", a, "music_default_db", -40, 0, 0.5, 1, " dB")
        self.check(f, "Proteção contra clipping (só atua acima de 0 dBFS)", a, "peak_protection", after=lambda: self.sv.audioSettingsChanged.emit())
        self.combo(f, "Bitrate do áudio exportado", a, "export_audio_kbps", [(320, "AAC 320 kbps"), (256, "AAC 256 kbps"), (192, "AAC 192 kbps"), (128, "AAC 128 kbps")])

    def _export(self, v) -> None:
        e = self.cfg.export
        f = self.section(v, "Exportação (padrões)", "rocket")
        self.combo(f, "Resolução", e, "preset", [("720p", "720p"), ("1080p", "1080p"), ("1440p", "1440p"), ("2160p", "4K"), ("project", "Igual ao projeto")])
        self.combo(f, "Codec", e, "codec", [("h264", "H.264"), ("h265", "H.265 / HEVC")])
        self.combo(f, "Codificador", e, "encoder", [("auto", "Automático"), ("nvenc", "GPU NVIDIA (NVENC)"), ("cpu", "CPU")], True)
        self.combo(f, "Qualidade", e, "quality", [("max", "Máxima"), ("high", "Alta"), ("balanced", "Equilibrada"), ("small", "Compacta")])
        self.combo(f, "Contêiner", e, "container", [("mp4", "MP4"), ("mkv", "MKV"), ("mov", "MOV")])
        self.line(f, "Pasta de exportação", e, "out_dir", browse=True)

    def _cache(self, v) -> None:
        c = self.cfg.cache
        f = self.section(v, "Cache", "layers")
        self.spin(f, "Limite de tamanho", c, "max_gb", 2, 2000, 1, 1, " GB")
        self.check(f, "Limpar automaticamente o que foi usado há mais tempo", c, "auto_cleanup")
        self.sizes = label("", "muted", wrap=True)
        f.addRow("Em uso", self.sizes)
        names = {"thumbs": "Miniaturas", "waveforms": "Formas de onda", "proxies": "Proxies", "analysis": "Análises", "previews": "Prévias e partes", "pcm": "Áudio original (PCM)", "tmp": "Temporários"}
        for k in KINDS:
            b = make_button(f"Limpar {names[k].lower()}", "trash", "flat")
            b.clicked.connect(lambda _c=False, k=k: self._clear(k))
            f.addRow("", b)
        allb = make_button("Limpar TODO o cache", "trash")
        allb.clicked.connect(lambda: self._clear(None))
        f.addRow("", allb)
        f.addRow("", label("O histórico de partes usadas NÃO fica no cache: limpar o cache nunca apaga o histórico.", "dim", wrap=True))
        self._sizes()

    def _sizes(self) -> None:
        s = self.ctx.cache.sizes()
        self.sizes.setText(" · ".join(f"{k}: {v / 2**20:.0f} MB" for k, v in s.items()) + f"  (total {sum(s.values()) / 2**30:.2f} GB)")

    def _clear(self, kind) -> None:
        if QMessageBox.question(self, "Limpar cache", "Apagar este cache? Ele será recriado quando preciso (a análise e as prévias podem demorar de novo).") == QMessageBox.Yes:
            freed = self.ctx.cache.clear(kind)
            self.ctx.pcm.close()
            self._sizes()
            self.sv.toast("ok", f"{freed / 2**20:.0f} MB liberados.")

    def _proxy(self, v) -> None:
        p = self.cfg.proxy
        f = self.section(v, "Proxy de prévia", "video")
        self.check(f, "Criar proxy automaticamente quando precisar", p, "auto")
        self.spin(f, "Altura do proxy", p, "height", 270, 1080, 90, suffix=" px")
        self.spin(f, "Criar proxy para vídeos mais altos que", p, "when_taller_than", 720, 2160, 90, suffix=" px")
        f.addRow("", label("O proxy é só para a prévia ficar fluida. A exportação SEMPRE usa o arquivo original.", "dim", wrap=True))

    def _hw(self, v) -> None:
        hw = self.ctx.hw
        f = self.section(v, "Hardware detectado", "cpu")
        for k, val in (("CPU", f"{hw.cpu_name} ({hw.cores} núcleos / {hw.threads} threads)"), ("RAM", f"{hw.ram_total_gb:.0f} GB"),
                       ("GPU", f"{hw.gpu.name or 'não detectada'}" + (f" · {hw.gpu.vram_total_gb:.0f} GB · driver {hw.gpu.driver}" if hw.gpu.present else "")),
                       ("NVENC (testado de verdade)", "H.264 ✔" + (" · HEVC ✔" if hw.nvenc_hevc else "") if hw.nvenc_h264 else "indisponível"),
                       ("NVDEC", "disponível" if hw.nvdec else "indisponível"), ("FFmpeg", hw.ffmpeg_version)):
            f.addRow(k, label(val, "muted", wrap=True))
        self.line(f, "Pasta do FFmpeg (opcional)", self.cfg, "ffmpeg_path", browse=True)
        b = make_button("Detectar o hardware de novo", "refresh")
        b.clicked.connect(self._redetect)
        f.addRow("", b)

    def _redetect(self) -> None:
        ff.reset_tool_cache()
        reset_detection()
        from hardware.detect import detect_hardware
        self.ctx.hw = detect_hardware()
        self.ctx.refresh_profile()
        self.sv.toast("ok", "Hardware detectado de novo. Reabra Configurações para ver os valores.")

    def _shortcuts(self, v) -> None:
        f = self.section(v, "Atalhos de teclado", "gear")
        self._keys: dict[str, QKeySequenceEdit] = {}
        for name, text in SHORTCUT_LABELS.items():
            e = QKeySequenceEdit(QKeySequence(self.cfg.shortcuts.get(name, DEFAULT_SHORTCUTS.get(name, ""))))
            e.keySequenceChanged.connect(lambda seq, n=name: self._set_key(n, seq))
            self._keys[name] = e
            f.addRow(text, e)
        b = make_button("Restaurar atalhos padrão", "refresh")
        b.clicked.connect(self._reset_keys)
        f.addRow("", b)

    def _set_key(self, name: str, seq: QKeySequence) -> None:
        self.cfg.shortcuts[name] = seq.toString()
        self._save()
        self.sv.shortcutsChanged.emit()

    def _reset_keys(self) -> None:
        for n, e in self._keys.items():
            e.setKeySequence(QKeySequence(DEFAULT_SHORTCUTS[n]))

    def _folders(self, v) -> None:
        f = self.section(v, "Pastas", "folder")
        for name, p in (("Dados do usuário", paths.data_home()), ("Projetos", paths.projects_dir()), ("Exportações padrão", paths.exports_dir()),
                        ("Cache", paths.cache_dir()), ("Modelos de IA", paths.models_dir()), ("Backups", paths.backups_dir()), ("Histórico de partes usadas", paths.history_dir()),
                        ("Registros (logs)", paths.logs_dir())):
            row = QHBoxLayout()
            row.addWidget(label(str(p), "muted"), 1)
            b = make_button("Abrir", "folder", "flat")
            b.clicked.connect(lambda _c=False, p=p: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p))))
            row.addWidget(b)
            host = QWidget()
            host.setLayout(row)
            row.setContentsMargins(0, 0, 0, 0)
            f.addRow(name, host)

    def _autosave(self, v) -> None:
        a = self.cfg.autosave
        f = self.section(v, "Autosave e backup", "save")
        self.check(f, "Salvar automaticamente em segundo plano", a, "enabled", True)
        self.spin(f, "Intervalo", a, "interval_s", 5, 600, 5, suffix=" s", refresh=True)
        self.spin(f, "Versões de backup guardadas", a, "keep_backups", 2, 100, 1)
        f.addRow("", label("O projeto é gravado de forma atômica (sem arquivo pela metade) e os arquivos de mídia originais nunca são modificados.", "dim", wrap=True))
