"""AUTOTESTE da interface com o Qt REAL (python main.py --selftest).

Roda sem abrir janela (plataforma 'offscreen'): desenha todos os ícones, constrói a janela principal, importa mídia sintética,
deixa a IA analisar e montar, usa eventos REAIS de mouse/teclado (QTest) na timeline, renderiza a prévia, exporta um vídeo e
tira uma captura de tela de cada página. Grava o relatório em <dados>/diagnostico/relatorio.txt.
Cada passo é isolado: uma falha não impede os outros, e o traceback completo vai para o relatório."""
from __future__ import annotations

import faulthandler
import os
import platform
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path


class Report:
    """Relatório incremental: sobrevive a travamentos e encerramentos forçados."""
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.failed = 0
        self.skipped = 0
        configured = os.environ.get("AIAE_SELFTEST_LOG", "").strip()
        self.path = Path(configured) if configured else None
        self.trace_stream = None
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text("AI AUTO EDITOR — autoteste iniciado\n", encoding="utf-8")
            # Se o processo Qt/FFmpeg bloquear, o runner ainda registra as pilhas
            # de todas as threads antes do watchdog encerrar o executável.
            self.trace_stream = self.path.open("ab")
            faulthandler.dump_traceback_later(120, repeat=True, file=self.trace_stream)

    def close(self) -> None:
        """Libera o arquivo usado pelo faulthandler (obrigatório no Windows)."""
        faulthandler.cancel_dump_traceback_later()
        if self.trace_stream is not None and not self.trace_stream.closed:
            self.trace_stream.flush()
            self.trace_stream.close()

    def _persist(self, line: str) -> None:
        print(line, flush=True)
        if self.path:
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(line + "\n")
                stream.flush()

    def begin(self, name: str) -> None:
        self._persist(f"[INICIO] {name} — {time.strftime('%Y-%m-%d %H:%M:%S')}")

    def add(self, status: str, name: str, detail: str = "") -> None:
        line = f"[{status:5s}] {name}" + (f"\n        {detail}".rstrip() if detail else "")
        self.lines.append(line)
        if status == "FALHA":
            self.failed += 1
        elif status == "PULOU":
            self.skipped += 1
        self._persist(line)


def run(argv: list[str]) -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen" if "--janela" not in argv else os.environ.get("QT_QPA_PLATFORM", ""))
    if not os.environ.get("QT_QPA_PLATFORM"):
        os.environ.pop("QT_QPA_PLATFORM", None)
    rep = Report()
    rep.begin("Preparar diretório temporário e ambiente Qt")
    home = Path(tempfile.mkdtemp(prefix="aae_selftest_"))
    os.environ["AIAE_HOME"] = str(home)
    shots = home / "capturas"
    shots.mkdir(exist_ok=True)
    from app.version import APP_NAME, __version__
    print(f"{APP_NAME} {__version__} — autoteste da interface\n")

    def step(name: str, fn, skip_if_stub: bool = False):
        rep.begin(name)
        try:
            import PySide6
            if skip_if_stub and getattr(PySide6, "__stub__", False):
                rep.add("PULOU", name, "(Qt simulado)")
                return None
            result = fn()
            rep.add("OK", name, result if isinstance(result, str) else "")
            return result
        except Exception:  # noqa: BLE001
            rep.add("FALHA", name, traceback.format_exc().replace("\n", "\n        "))
            return None

    # ---------------------------------------------------------------- ambiente
    try:
        import PySide6
        from PySide6 import QtCore
        rep.add("OK", "PySide6", f"PySide6 {getattr(PySide6, '__version__', '?')} / Qt {QtCore.qVersion() if hasattr(QtCore, 'qVersion') else '?'}")
    except ImportError as exc:
        rep.add("FALHA", "PySide6 instalado", str(exc))
        return _finish(rep, home)
    rep.add("OK", "Sistema", f"{platform.platform()} · Python {sys.version.split()[0]}")

    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication(sys.argv[:1])

    # O autoteste roda sem usuário: diálogos modais de erro bloqueiam o event loop
    # e fazem o CI parecer travado. Registra falhas em vez de abrir caixas modais.
    modal_errors: list[str] = []
    def _capture_warning(_parent, title, message, *args, **kwargs):
        modal_errors.append(f"{title}: {message}")
        return QMessageBox.StandardButton.Ok
    QMessageBox.warning = staticmethod(_capture_warning)

    def pump(seconds: float = 0.05) -> None:
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    from ui.theme import apply_theme
    step("Tema (QSS) e fonte Inter", lambda: f"fonte em uso: {apply_theme(app)}")

    def icons():
        from PySide6.QtGui import QColor
        from ui.icons import ICONS, icon
        empty = []
        for name in ICONS:
            img = icon(name, "#FFFFFF", 24).pixmap(24, 24).toImage()
            if not any(img.pixelColor(x, y).alpha() > 40 for x in range(0, img.width(), 2) for y in range(0, img.height(), 2)):
                empty.append(name)
        assert not empty, f"ícones que desenharam vazio: {empty}"
        return f"{len(ICONS)} ícones desenhados"
    step("Ícones vetoriais (QPainter real)", icons, True)

    # ---------------------------------------------------------------- contexto e janela
    from app.context import AppContext
    from app.settings import Settings
    cfg = Settings()
    cfg.ai.use_ollama = False
    cfg.ai.whisper_enabled = False
    # O smoke test CI não instala pesos/dependências opcionais CUDA:
    # mantém a análise determinística e sem tentativas de baixar modelos.
    cfg.ai.silero_vad_enabled = False
    cfg.ai.scene_detector_enabled = False
    # O autoteste não tem operador para responder ao diálogo de reutilização.
    # Desativa a geração automática e solicita uma montagem curta explicitamente
    # após a análise, usando apenas os segmentos inéditos disponíveis.
    cfg.montage.auto_generate = False
    cfg.montage.target_seconds = 20.0
    cfg.export.preset = "project"
    cfg.export.quality = "balanced"
    cfg.export.encoder = "auto"
    ctx = step("Contexto (hardware, FFmpeg, histórico)", lambda: AppContext(cfg))
    if ctx is None:
        return _finish(rep, home)
    for c in ctx.system_check():
        rep.add("OK" if c.ok else ("FALHA" if c.critical else "AVISO"), f"Requisito: {c.name}", c.detail + (f" → {c.fix}" if (not c.ok and c.fix) else ""))
    from ui.bridge import Bridge, Services
    from ui.main_window import MainWindow
    bridge = Bridge()
    sv = Services(ctx, bridge)
    win = step("Construir a janela principal", lambda: MainWindow(sv))
    if win is None:
        return _finish(rep, home)
    analysis_errors: list[str] = []
    # Substitui o callback modal do painel durante o teste headless.
    def _capture_analysis_error(message: str) -> None:
        analysis_errors.append(message)
        win.edit.moments._reset("A análise falhou.")
    win.edit.moments._failed = _capture_analysis_error
    win.resize(1560, 940)
    win.show()
    pump(0.3)

    def pages():
        out = []
        for k in win.pages:
            win.go(k)
            pump(0.15)
            pm = win.grab()
            path = shots / f"pagina_{k}.png"
            pm.save(str(path))
            out.append(f"{k} {pm.width()}x{pm.height()}")
        win.go("edit")
        return "capturas em " + str(shots) + " :: " + ", ".join(out)
    step("Todas as páginas desenham (capturas de tela)", pages)

    def wait_idle(timeout=240.0):
        t0 = time.monotonic()
        last_report = t0
        pump(0.3)
        while time.monotonic() - t0 < timeout:
            pump(0.1)
            active = ctx.tasks.active()
            now = time.monotonic()
            if now - last_report >= 15.0:
                detail = "; ".join(
                    f"{t.name} [{t.state}] {t.progress:.0%} {t.message}".strip()
                    for t in active
                ) or "nenhuma tarefa ativa"
                rep._persist(f"[PULSO] espera há {now - t0:.0f}s: {detail}")
                last_report = now
            if not active:
                pump(0.5)
                if not ctx.tasks.active():
                    return
        active = ctx.tasks.active()
        detail = "; ".join(f"{t.name} [{t.state}] {t.progress:.0%} {t.message}" for t in active)
        raise TimeoutError("tarefas não terminaram em 240s: " + (detail or "estado desconhecido"))

    # ---------------------------------------------------------------- mídia sintética + fluxo da IA
    media = home / "teste.mp4"

    def make_media():
        cmd = [ctx_ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=45",
               "-f", "lavfi", "-i", "sine=frequency=330:duration=45", "-f", "lavfi", "-i", "anoisesrc=duration=45:color=pink:amplitude=0.4",
               "-filter_complex", "[2:a]volume='if(between(mod(t,15),12,13),1,0.02)':eval=frame[n];[1:a][n]amix=inputs=2:duration=first[a]",
               "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(media)]
        subprocess.run(cmd, check=True, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return f"{media.stat().st_size // 1024} KB"

    def ctx_ffmpeg():
        from media import ffmpeg_tools as ff
        return ff.find_tool("ffmpeg")
    step("Gerar vídeo de teste (FFmpeg)", make_media)

    def flow():
        win.edit.media.import_paths([str(media)])
        wait_idle()
        if analysis_errors:
            raise RuntimeError("A análise automática falhou: " + " | ".join(analysis_errors))
        # Exercita a geração no fluxo de teste sem abrir diálogo modal de decisão.
        win.edit.montage.generate("initial", silent=True)
        if modal_errors:
            raise RuntimeError("O aplicativo tentou abrir um diálogo durante o autoteste: " + " | ".join(modal_errors))
        p = ctx.project
        assert len(p.media) == 1, "a mídia não foi importada"
        assert p.moments, "a análise não achou momentos"
        assert p.clips_on("V1"), "a montagem automática não criou clipes"
        assert p.validate() == [], p.validate()[:3]
        return f"{len(p.moments)} momentos, {len(p.clips_on('V1'))} cortes, {p.video_end_time():.1f}s"
    step("Importar → analisar → montar (automático)", flow)

    # ---------------------------------------------------------------- mouse e teclado REAIS na timeline
    def mouse():
        from PySide6.QtTest import QTest
        from timeline.geometry import clip_rect
        tl = win.edit.tl
        win.edit.set_mode("manual")
        win.edit.center.setSizes([200, 600])
        pump(0.3)
        p = ctx.project
        clips = p.clips_on("V1")
        assert len(clips) >= 2, "preciso de 2 clipes para testar o arraste"
        c = clips[1]
        lane = next((tr, y0, h) for tr, y0, h in tl.view.lanes(p) if tr.id == "V1")
        x0, y, w, ch = clip_rect(tl.view, lane[1], lane[2], c)
        pos = QPoint(int(x0 + w / 2), int(y + ch / 2))
        QTest.mouseClick(tl, Qt.LeftButton, Qt.NoModifier, pos)
        pump(0.05)
        assert tl.ui.selection == {c.id}, f"clique não selecionou o clipe certo: {tl.ui.selection}"
        before = [(x.id, x.start, x.duration) for x in p.clips_on("V1")]
        QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, pos)
        for i in range(1, 9):
            QTest.mouseMove(tl, QPoint(pos.x() - 40 * i, pos.y()))
            pump(0.01)
        QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, QPoint(pos.x() - 320, pos.y()))
        pump(0.1)
        after = [(x.id, x.start, x.duration) for x in p.clips_on("V1")]
        assert p.validate() == []
        assert after != before, "arrastar não alterou a posição/duração de nenhum clipe"
        p.undo()
        pump(0.05)
        restored = [(x.id, x.start, x.duration) for x in p.clips_on("V1")]
        assert restored == before, "Desfazer não restaurou posições e durações originais"

        # Regressão Qt real: press + release em outra faixa, SEM mouseMove intermediário.
        c = p.clips[c.id]
        lane_v1 = next((tr, y0, h) for tr, y0, h in tl.view.lanes(p) if tr.id == "V1")
        lane_v2 = next((tr, y0, h) for tr, y0, h in tl.view.lanes(p) if tr.id == "V2")
        x0, cy, cw, ch = clip_rect(tl.view, lane_v1[1], lane_v1[2], c)
        press_pos = QPoint(int(x0 + cw / 2), int(cy + ch / 2))
        release_pos = QPoint(press_pos.x(), int(lane_v2[1] + lane_v2[2] / 2))
        QTest.mousePress(tl, Qt.LeftButton, Qt.NoModifier, press_pos)
        QTest.mouseRelease(tl, Qt.LeftButton, Qt.NoModifier, release_pos)
        pump(0.1)
        assert p.clips[c.id].track_id == "V2", (
            "o release sem mouseMove não moveu o clipe para a faixa V2"
        )
        assert p.validate() == []
        p.undo()
        pump(0.05)
        assert p.clips[c.id].track_id == "V1", (
            "desfazer não restaurou a faixa original após o arraste Qt"
        )
        return "arraste contínuo, release sem mouseMove, troca de faixa e desfazer funcionam"
    step("Timeline: clique, arraste e desfazer com mouse real (QTest)", mouse, True)

    def keys():
        from PySide6.QtTest import QTest
        tl = win.edit.tl
        tl.setFocus()
        ctx.project.clips_on("V1")
        pv = win.preview
        QTest.keyClick(win, Qt.Key_Space)
        pump(0.3)
        playing = pv.playing
        QTest.keyClick(win, Qt.Key_Space)
        pump(0.1)
        assert playing, "Espaço não iniciou a reprodução"
        assert not pv.playing, "Espaço não pausou"
        return "Espaço reproduz/pausa"
    step("Atalho de teclado (Espaço) com teclado real", keys, True)

    def wheel():
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QWheelEvent
        tl = win.edit.tl
        z0 = tl.view.px_per_sec
        ev = QWheelEvent(QPointF(400, 100), QPointF(400, 100), QPoint(0, 0), QPoint(0, 120), Qt.NoButton, Qt.ControlModifier, Qt.NoScrollPhase, False)
        QApplication.sendEvent(tl, ev)
        pump(0.05)
        assert tl.view.px_per_sec > z0, "Ctrl+roda não fez zoom"
        return f"zoom {z0:.0f} → {tl.view.px_per_sec:.0f} px/s"
    step("Timeline: Ctrl + roda do mouse = zoom", wheel, True)

    # ---------------------------------------------------------------- prévia
    def preview():
        pv = win.preview
        pv.seek(1.0)
        t0 = time.time()
        while pv.image is None and time.time() - t0 < 10:
            pump(0.05)
        assert pv.image is not None and not pv.image.isNull(), "a prévia não renderizou nenhum quadro"
        win.edit.preview_panel.grab().save(str(shots / "previa.png"))
        return f"quadro {pv.image.width()}x{pv.image.height()}; áudio da prévia: {'sim' if pv.player is not None else 'sem QtMultimedia'}"
    step("Prévia renderiza o quadro da montagem", preview, True)

    # ---------------------------------------------------------------- exportação
    def export():
        p = ctx.project
        p.update_settings(width=640, height=360)
        for c in list(p.clips.values()):                                     # exporta só os primeiros segundos para ser rápido
            if c.start > 4.0:
                p.remove_clip(c.id)
        out = home / "saida.mp4"
        es = ctx.encode_settings("project", bitrate_kbps=0)
        holder = {}
        info = sv.run("Exportar (autoteste)", ctx.export_job(out, es), lambda r: holder.update(res=r), lambda m: holder.update(err=m), group="export")
        wait_idle(300)
        assert "err" not in holder, holder.get("err")
        assert "res" in holder, f"tarefa de exportação terminou sem callback de resultado; tarefa={info.state}, erro={info.error!r}"
        res = holder["res"]
        assert res.validation.ok, res.validation.problems
        return f"{res.path.name}: {res.size // 1024} KB, {res.duration:.1f}s, {res.encoder}{' (GPU)' if res.gpu else ''}; {res.warnings[:2]}"
    step("Exportar e validar o arquivo", export)

    # ---------------------------------------------------------------- encerrar
    def close():
        # Não chamar closeEvent diretamente: ele pode abrir QMessageBox modal
        # para confirmar tarefas pendentes, bloqueando o CI sem usuário.
        ctx.tasks.cancel_all()
        deadline = time.time() + 5.0
        while ctx.tasks.active() and time.time() < deadline:
            pump(0.05)
        try:
            win.preview.shutdown()
        finally:
            win.hide()
            win.deleteLater()
            ctx.shutdown()
            pump(0.1)
        return "janela, preview e contexto encerrados sem diálogo modal"
    step("Encerrar com segurança", close)
    return _finish(rep, home)


def _finish(rep: Report, home: Path) -> int:
    out = home / "relatorio.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(rep.lines) + f"\n\nRESULTADO: {rep.failed} falha(s), {rep.skipped} pulado(s)\n"
    out.write_text(text, encoding="utf-8")
    try:
        from app import paths
        # O autoteste usa AIAE_HOME temporário para isolar projetos/cache.
        # O relatório final também precisa ficar no diretório persistente normal do usuário.
        override = os.environ.pop("AIAE_HOME", None)
        try:
            dest = paths.logs_dir() / "autoteste_relatorio.txt"
        finally:
            if override is not None:
                os.environ["AIAE_HOME"] = override
        dest.write_text(text, encoding="utf-8")
        print(f"\nRelatório gravado em:\n  {out}\n  {dest}")
    except Exception:
        print(f"\nRelatório gravado em: {out}")
    final_line = f"RESULTADO: {rep.failed} falha(s), {rep.skipped} pulado(s)"
    rep._persist(final_line)
    rep.close()
    return 1 if rep.failed else 0
