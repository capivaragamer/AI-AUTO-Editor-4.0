"""Executado em SUBPROCESSO pelo test_ui_smoke: instala o stub do Qt e exercita a interface inteira com dados reais."""
import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests" / "qt_stub"))
sys.path.insert(0, str(ROOT))
os.environ["AIAE_HOME"] = tempfile.mkdtemp(prefix="aae_smoke_home_")
import _stub  # noqa: E402
_stub.install()

from PySide6.QtCore import Qt  # noqa: E402  (é o stub)
from app.context import AppContext  # noqa: E402
from app.settings import Settings  # noqa: E402
from hardware.monitor import Telemetry  # noqa: E402
from tests import synth  # noqa: E402
from ui.bridge import Bridge, Services  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402

errors: list[str] = []


def step(name):
    def deco(fn):
        try:
            fn()
            print(f"OK    {name}", flush=True)
        except Exception:  # noqa: BLE001
            errors.append(name)
            print(f"FALHA {name}\n{traceback.format_exc()}", flush=True)
        return fn
    return deco


def wait_idle(timeout=180):
    t0 = time.time()
    time.sleep(0.2)
    while time.time() - t0 < timeout:
        if not ctx.tasks.active():
            time.sleep(0.4)
            if not ctx.tasks.active():
                return
        time.sleep(0.2)
    raise TimeoutError("tarefas não terminaram: " + ", ".join(t.name for t in ctx.tasks.active()))


class Pos:
    def __init__(self, x, y): self._x, self._y = x, y
    def x(self): return self._x
    def y(self): return self._y


class Mods:
    def __init__(self, bits=0): self.b = bits
    def __and__(self, o): return 0


class Ev:
    def __init__(self, x=0, y=0, button=None, dx=0, dy=0, key=None, text=""):
        self._p, self._b, self._d, self._k, self._t = Pos(x, y), button, Pos(dx, dy), key, text
    def position(self): return self._p
    def button(self): return self._b
    def buttons(self): return 0
    def modifiers(self): return Mods()
    def angleDelta(self): return self._d
    def key(self): return self._k
    def text(self): return self._t
    def accept(self): pass


cfg = Settings()
cfg.ai.use_ollama = False
cfg.ai.whisper_enabled = False
cfg.export.preset = "project"
cfg.export.quality = "balanced"
cfg.export.encoder = "cpu"
ctx = AppContext(cfg)
bridge = Bridge()
sv = Services(ctx, bridge)
toasts = []
bridge.toast.connect(lambda lvl, msg: toasts.append((lvl, msg)))
win = None


@step("construir a MainWindow (todas as páginas)")
def _():
    global win
    win = MainWindow(sv)
    assert set(win.pages) == {"home", "edit", "library", "projects", "models", "export", "settings", "about"}


tmp = Path(tempfile.mkdtemp(prefix="aae_smoke_"))
game = tmp / "gameplay.mp4"
synth.make_event_video(game, duration=70, fps=15, events=synth.DEFAULT_EVENTS[:6], seed=3)
tone = tmp / "musica.wav"
import numpy as np  # noqa: E402
t = np.arange(48000 * 20) / 48000
synth.write_wav(tone, np.stack([np.sin(2 * np.pi * 330 * t) * 0.3] * 2, axis=1))
from PIL import Image  # noqa: E402
logo = tmp / "logo.png"
Image.new("RGBA", (120, 60), (255, 200, 0, 255)).save(logo)


@step("navegar por todas as páginas e modos")
def _():
    for k in win.pages:
        win.go(k)
    for m in ("analysis", "montage", "manual", "preview", "audio", "overlays", "export"):
        win.edit.set_mode(m)
    win.go("edit")


@step("importar mídia (tarefa em segundo plano) -> análise automática -> montagem automática")
def _():
    win.edit.media.import_paths([str(game), str(tone), str(logo)])
    wait_idle(240)
    p = ctx.project
    assert len(p.media) == 3, list(p.media)
    assert p.moments, "a análise automática deveria ter achado momentos"
    assert p.clips_on("V1"), "a montagem automática deveria ter criado clipes na V1"
    assert p.validate() == []
    assert any("importado" in m for _l, m in toasts), toasts


@step("ajustar o projeto para exportar rápido (320x180)")
def _():
    ctx.project.update_settings(width=320, height=180)
    sv.projectChanged.emit(None)


@step("selecionar clipe e editar propriedades pelos controles do painel")
def _():
    p = ctx.project
    c = p.clips_on("V1")[0]
    win.edit.tl.controller.select([c.id], primary=c.id)
    win.edit.props.refresh()
    win.edit.props.vol.valueChanged.emit(-6.0)
    assert abs(p.clips[c.id].volume_db + 6.0) < 1e-6
    win.edit.props.fin.valueChanged.emit(0.4)
    assert abs(p.clips[c.id].fade_in - 0.4) < 1e-6
    win.edit.props.mute.toggled.emit(True)
    assert p.clips[c.id].muted
    win.edit.props.opa.valueChanged.emit(80)
    assert abs(p.clips[c.id].transform.opacity - 0.8) < 1e-6
    win.edit.props.speed.valueChanged.emit(1.0)
    win.edit.props.dur.valueChanged.emit(max(1.0, p.clips[c.id].duration - 0.5))
    assert p.validate() == []


@step("timeline: pintar, mouse (selecionar/arrastar/aparar), roda, teclado")
def _():
    tl = win.edit.tl
    tl.resizeEvent(None)
    tl.paintEvent(None)
    p = ctx.project
    c = p.clips_on("V1")[1]
    lane = next((tr, y0, h) for tr, y0, h in tl.view.lanes(p) if tr.id == "V1")
    from timeline.geometry import clip_rect
    x0, y, w, ch = clip_rect(tl.view, lane[1], lane[2], c)
    cx, cy = x0 + w / 2, y + ch / 2
    tl.mousePressEvent(Ev(cx, cy, Qt.LeftButton))
    for i in range(1, 6):
        tl.mouseMoveEvent(Ev(cx + 12 * i, cy, Qt.LeftButton))
    tl.paintEvent(None)                                   # pinta com o fantasma do arraste
    tl.mouseReleaseEvent(Ev(cx + 60, cy, Qt.LeftButton))
    assert p.validate() == []
    tl.mouseDoubleClickEvent(Ev(cx, cy, Qt.LeftButton))
    tl.wheelEvent(Ev(cx, cy, dx=0, dy=120))
    tl.keyPressEvent(Ev(key=Qt.Key_Escape))
    tl.leaveEvent(None)
    win.edit.timeline_panel.b_split.clicked.emit(False)
    win.edit.timeline_panel.b_dup.clicked.emit(False)
    win.edit.timeline_panel.b_undo.clicked.emit(False)
    win.edit.timeline_panel.b_redo.clicked.emit(False)
    win.edit.timeline_panel.zoom.valueChanged.emit(40)
    win.edit.timeline_panel.mode.currentIndexChanged.emit(1)
    win.edit.timeline_panel.hbar.valueChanged.emit(10)
    win.edit.timeline_panel.snap.toggled.emit(False)
    assert p.validate() == []


@step("painel de momentos: lista completa, filtros, adicionar e pré-visualizar")
def _():
    mp = win.edit.moments
    mp._toggle()
    mp.refresh()
    mp.rel.currentIndexChanged.emit(0)
    mp.search.textChanged.emit("explos")
    ids = sorted(ctx.project.moments, key=lambda i: -ctx.project.moments[i].score)[:2]
    before = len(ctx.project.clips)
    win.edit._add_moments(ids)
    assert len(ctx.project.clips) > before
    win.edit._preview_moment(ids[0])
    win.preview.exit_source()
    assert ctx.project.validate() == []


@step("painel de montagem: gerar novas partes (inéditas) e inventário")
def _():
    mt = win.edit.montage
    mt.refresh_inventory()
    mt.generate("initial")
    wait_idle(240)
    mt.generate("new_parts")
    wait_idle(240)
    assert ctx.project.validate() == []


@step("painéis de áudio, overlays e quick tools")
def _():
    win.edit.audio.refresh()
    win.edit.audio.duck.toggled.emit(True)
    win.edit.audio.depth.valueChanged.emit(-12.0)
    win.edit.audio._measure()
    wait_idle(60)
    win.edit.overlays.add_text()
    win.edit.overlays.opa.valueChanged.emit(50)
    assert any(c.kind == "text" for c in ctx.project.clips.values())
    win.edit.audio.duck.toggled.emit(False)


@step("prévia: renderizar quadro, reproduzir/pausar, seek")
def _():
    pv = win.preview
    pv.seek(1.0)
    time.sleep(0.8)
    assert pv.image is not None
    pv.play()
    time.sleep(0.4)
    pv.pause()
    win.edit.seek(2.0)
    win.edit.preview_panel._update_time(2.0)
    win.edit.preview_panel._cut(1)


@step("exportar pela página de exportação (tarefa real, validada)")
def _():
    ex = win.edit.export
    out = tmp / "saida.mp4"
    ex.path.setText(str(out))
    ex.start()
    wait_idle(300)
    assert out.exists() and out.stat().st_size > 10_000, "arquivo exportado não existe"
    assert len(ctx.history.list_exports()) == 1
    win.pages["export"].refresh()


@step("configurações, Turbo, modelos, projetos, início, biblioteca")
def _():
    win._turbo(True)
    assert ctx.settings.performance.turbo and ctx.profile.turbo
    win._turbo(False)
    sp = win.pages["settings"]
    sp._sizes()
    sp._prof()
    sp._set_key("split", None) if False else None
    win.pages["models"].refresh()
    win.pages["projects"].refresh()
    win.pages["home"].refresh_recent()
    win.pages["home"].on_telemetry(Telemetry(cpu_pct=12, ram_pct=34, ram_used_gb=10, ram_total_gb=32, gpu_pct=None, vram_used_gb=None))
    win.on_telemetry(Telemetry(cpu_pct=12, ram_pct=34, gpu_pct=18, gpu_temp_c=63))
    win.pages["library"].panel.refresh()
    win.pages["library"]._sel()
    win.pages["about"].refresh()
    win.refresh_status()


@step("projeto: salvar, novo, abrir de volta, autosave")
def _():
    win.save_project()
    path = ctx.project.path
    win.new_project()
    win.open_path(path)
    assert ctx.project.clips and ctx.project.validate() == []
    ctx.project.update_settings(width=640)
    win._autosave_tick()
    win.autosave.timeout.emit()


@step("encerrar")
def _():
    class CE:
        def accept(self): pass
        def ignore(self): pass
    win.closeEvent(CE())


if errors:
    print("\nFALHARAM:", ", ".join(errors))
    sys.exit(1)
print("UI-SMOKE: tudo certo")
