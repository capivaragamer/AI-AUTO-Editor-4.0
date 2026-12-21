"""CONTROLADOR DA TIMELINE — a máquina de estados do mouse e do teclado, sem Qt.

Regras que garantem comportamento previsível (sem conflito entre clique, seleção, arraste, divisão e playhead):
  * Só UM estado ativo por vez: IDLE | PLAYHEAD | CLIP_PRESS | MOVE | TRIM_PRESS | TRIM | BOX_PENDING | BOX | PAN | LANE_RESIZE.
  * Nada é gravado no modelo durante o arraste: o "fantasma" vem de Project.simulate() (a própria operação executada e
    desfeita), então o que aparece é EXATAMENTE o que será aplicado ao soltar. Soltar = UMA transação (um Ctrl+Z).
  * Esc cancela qualquer operação em andamento sem tocar no modelo.
  * Clique e arraste só se distinguem depois de 4 px de movimento.
  * Hit-test e desenho usam as mesmas funções de geometria (timeline/geometry.py).
"""
from __future__ import annotations

from typing import Callable, Protocol

from editor.model import Clip, Project
from editor.ops import EditError, Editor
from timeline.geometry import EDGE_PX, TimelineView, clip_rect
from timeline.state import BTN_LEFT, BTN_MIDDLE, BTN_RIGHT, MOD_ALT, MOD_CTRL, MOD_SHIFT, DragPreview, Hit, UIState

DRAG_PX = 4
SNAP_PX = 9
BTN_SIZE = 14


class TimelineHost(Protocol):
    def repaint(self) -> None: ...
    def set_cursor(self, name: str) -> None: ...
    def seek(self, t: float) -> None: ...
    def context_menu(self, hit: Hit, x: int, y: int) -> None: ...
    def clip_double_clicked(self, clip_id: str) -> None: ...
    def status(self, msg: str) -> None: ...
    def selection_changed(self) -> None: ...
    def view_changed(self) -> None: ...


def header_buttons(view: TimelineView, tr, y0: float, h: float) -> list[tuple[str, float, float, int]]:
    """Botões do cabeçalho da faixa: (nome, x, y, tamanho). Vídeo: olho, cadeado, som. Áudio: som, solo, cadeado."""
    names = ["eye", "lock", "mute"] if tr.kind == "video" else ["mute", "solo", "lock"]
    x = view.header_w - 8 - BTN_SIZE * len(names) - 4 * (len(names) - 1)
    y = y0 + 5                                    # linha de cima; o subtítulo da faixa fica embaixo com a largura toda
    out = []
    for n in names:
        out.append((n, x, y, BTN_SIZE))
        x += BTN_SIZE + 4
    return out


class TimelineController:
    def __init__(self, project: Project, editor: Editor, host: TimelineHost, view: TimelineView | None = None,
                 ui: UIState | None = None) -> None:
        self.p, self.e, self.host = project, editor, host
        self.view = view or TimelineView()
        self.ui = ui or UIState()
        self.state = "IDLE"
        self._press: dict = {}
        self._pan: tuple | None = None
        self.snap_px = SNAP_PX

    # ================================================================== consultas
    def hit_test(self, x: float, y: float) -> Hit:
        v, p = self.view, self.p
        if y < v.ruler_h:
            return Hit("header") if x < v.header_w else Hit("ruler", t=max(0.0, v.x_to_time(x)))
        lane = v.track_at_y(p, y)
        if lane is None:
            return Hit("none", t=v.x_to_time(x))
        tr, y0, h = lane
        if x < v.header_w:
            if y >= y0 + h - 1:
                return Hit("lane_border", track_id=tr.id)
            for name, bx, by, bs in header_buttons(v, tr, y0, h):
                if bx - 2 <= x <= bx + bs + 2 and by - 2 <= y <= by + bs + 2:
                    return Hit("header_btn", track_id=tr.id, btn=name)
            return Hit("header", track_id=tr.id)
        t = v.x_to_time(x)
        if y >= y0 + h:                                       # nas frestas entre faixas
            return Hit("lane", track_id=tr.id, t=t)
        for c in p.clips_on(tr.id):
            x0, cy, w, ch = clip_rect(v, y0, h, c)
            if x0 <= x <= x0 + w and cy <= y <= cy + ch:
                edge = EDGE_PX if w >= 3 * EDGE_PX else max(2.0, w / 3)
                if self.ui.tool == "blade":
                    return Hit("clip", track_id=tr.id, clip_id=c.id, t=t)
                if x <= x0 + edge:
                    return Hit("clip_left", track_id=tr.id, clip_id=c.id, t=t)
                if x >= x0 + w - edge:
                    return Hit("clip_right", track_id=tr.id, clip_id=c.id, t=t)
                return Hit("clip", track_id=tr.id, clip_id=c.id, t=t)
        if tr.role == "original":                              # áudio original derivado dos clipes da V1 (ligado a eles)
            for c in p.clips_on("V1"):
                if c.kind != "video" or c.muted:
                    continue
                x0, cy, w, ch = clip_rect(v, y0, h, c)
                if x0 <= x <= x0 + w and cy <= y <= cy + ch:
                    return Hit("clip", track_id=tr.id, clip_id=c.id, t=t, derived=True)
        return Hit("lane", track_id=tr.id, t=t)

    def selected_clips(self) -> list[Clip]:
        return [self.p.clips[i] for i in self.ui.selection if i in self.p.clips]

    # ================================================================== seleção
    def select(self, ids, mode: str = "replace", primary: str = "") -> None:
        ids = {i for i in ids if i in self.p.clips}
        if mode == "replace":
            new = ids
        elif mode == "toggle":
            new = set(self.ui.selection) ^ ids
        else:
            new = set(self.ui.selection) | ids
        if new != self.ui.selection:
            self.ui.selection = new
            self.ui.primary = primary if primary in new else (next(iter(new)) if new else "")
            self.host.selection_changed()
        elif primary and primary in new:
            self.ui.primary = primary

    def prune_selection(self) -> None:
        gone = {i for i in self.ui.selection if i not in self.p.clips}
        if gone:
            self.ui.selection -= gone
            if self.ui.primary in gone:
                self.ui.primary = next(iter(self.ui.selection), "")
            self.host.selection_changed()

    def on_project_changed(self) -> None:
        self.prune_selection()
        self.view.clamp(self.p)
        self.host.repaint()

    # ================================================================== playhead
    def seek(self, t: float, scroll: bool = False) -> None:
        end = max(self.p.end_time(), self.p.video_end_time())
        t = min(max(0.0, self.p.settings.snap(t)), max(end, 0.0) + 3600)
        self.ui.playhead = t
        if scroll and self.view.ensure_visible(t, self.p):
            self.host.view_changed()
        self.host.seek(t)
        self.host.repaint()

    # ================================================================== snap
    def snap_points(self, exclude: set[str]) -> list[float]:
        pts = [0.0, self.ui.playhead]
        for c in self.p.clips.values():
            if c.id not in exclude:
                pts += [c.start, c.end]
        return pts

    def _snap_edges(self, edges: list[float], exclude: set[str], mods: int) -> tuple[float, float | None]:
        """Devolve (ajuste em segundos, ponto de snap) para a aresta mais próxima de um ponto de encaixe."""
        if not self.ui.snap or (mods & MOD_ALT):
            return 0.0, None
        thr = self.snap_px / self.view.px_per_sec
        best, best_d = None, thr
        for pt in self.snap_points(exclude):
            for e in edges:
                d = abs(pt - e)
                if d <= best_d:
                    best, best_d = (pt - e, pt), d
        return best if best else (0.0, None)

    # ================================================================== mouse
    def mouse_press(self, x: float, y: float, button: int, mods: int = 0) -> None:
        if self.state != "IDLE":
            self.cancel()
        hit = self.hit_test(x, y)
        self._press = {"x": x, "y": y, "hit": hit, "mods": mods, "button": button}
        if button == BTN_MIDDLE:
            self.state, self._pan = "PAN", (x, y, self.view.scroll_x, self.view.scroll_y)
            self.host.set_cursor("pan")
            return
        if button == BTN_RIGHT:
            if hit.clip_id and hit.clip_id not in self.ui.selection:
                self.select([hit.clip_id], primary=hit.clip_id)
            self.host.context_menu(hit, int(x), int(y))
            self.host.repaint()
            return
        if button != BTN_LEFT:
            return
        k = hit.kind
        if k == "ruler":
            self.state = "PLAYHEAD"
            self.seek(self._snap_time(hit.t, mods))
        elif k == "header_btn":
            self._toggle_header(hit)
        elif k == "lane_border":
            self.state = "LANE_RESIZE"
            self._press["h0"] = self.p.tracks[hit.track_id].height
        elif k in ("clip", "clip_left", "clip_right"):
            if self.ui.tool == "blade":
                self._blade(hit)
                return
            cid = hit.clip_id
            self._press["collapse"] = False
            if mods & (MOD_SHIFT | MOD_CTRL):
                self.select([cid], "toggle", primary=cid)
                if cid not in self.ui.selection:
                    return                                         # tirou da seleção: não inicia arraste
            elif cid not in self.ui.selection:
                self.select([cid], primary=cid)
            else:
                self._press["collapse"] = len(self.ui.selection) > 1     # só vira seleção única se NÃO arrastar
                self.ui.primary = cid
            self.state = "TRIM_PRESS" if k in ("clip_left", "clip_right") and not hit.derived else "CLIP_PRESS"
        else:                                                      # faixa vazia / nada: clique limpa, arraste faz seleção por área
            self.state = "BOX_PENDING"

    def mouse_move(self, x: float, y: float, buttons: int = 0, mods: int = 0) -> None:
        st = self.state
        if st == "IDLE":
            self._hover(x, y)
            return
        px, py = self._press.get("x", x), self._press.get("y", y)
        dist = abs(x - px) + abs(y - py)
        if st == "PLAYHEAD":
            self.seek(self._snap_time(self.view.x_to_time(x), mods))
            if x < self.view.header_w + 24 or x > self.view.width - 24:
                self.view.scroll_x += -14 if x < self.view.header_w + 24 else 14
                self.view.clamp(self.p)
                self.host.view_changed()
        elif st == "PAN":
            ox, oy, sx, sy = self._pan
            self.view.scroll_x, self.view.scroll_y = sx - (x - ox), sy - (y - oy)
            self.view.clamp(self.p)
            self.host.view_changed()
            self.host.repaint()
        elif st == "LANE_RESIZE":
            tid = self._press["hit"].track_id
            h = int(min(160, max(30, self._press["h0"] + (y - py))))
            if self.p.tracks[tid].height != h:
                self.p.update_track(tid, height=h)                  # visual: não entra no desfazer
                self.host.repaint()
        elif st in ("CLIP_PRESS", "TRIM_PRESS"):
            if dist >= DRAG_PX:
                self.state = "MOVE" if st == "CLIP_PRESS" else "TRIM"
                self._drag_update(x, y, mods)
        elif st in ("MOVE", "TRIM"):
            self._drag_update(x, y, mods)
        elif st == "BOX_PENDING":
            if dist >= DRAG_PX:
                self.state = "BOX"
                self._box_update(x, y)
        elif st == "BOX":
            self._box_update(x, y)

    def mouse_release(self, x: float, y: float, button: int = BTN_LEFT, mods: int = 0) -> None:
        st = self.state
        if st == "IDLE":
            return
        if button == BTN_RIGHT:
            return
        try:
            # Qt/Windows pode coalescer ou não entregar um mouseMove entre o press e
            # o release. O release também é uma posição válida para reconhecer o
            # gesto: não exigir um evento intermediário para mover/aparar/selecionar.
            if st in ("CLIP_PRESS", "TRIM_PRESS", "BOX_PENDING"):
                px, py = self._press.get("x", x), self._press.get("y", y)
                if abs(x - px) + abs(y - py) >= DRAG_PX:
                    if st == "CLIP_PRESS":
                        self.state = "MOVE"
                    elif st == "TRIM_PRESS":
                        self.state = "TRIM"
                    else:
                        self.state = "BOX"
                    st = self.state
                    if st == "BOX":
                        self._box_update(x, y)
                    else:
                        self._drag_update(x, y, mods)

            if st == "MOVE":
                # Recalcula a prévia na coordenada exata do release para que
                # validação, snap e resultado confirmado sejam sempre iguais.
                self._drag_update(x, y, mods)
                self._commit_move(x, y, mods)
            elif st == "TRIM":
                self._drag_update(x, y, mods)
                self._commit_trim(x, mods)
            elif st == "CLIP_PRESS":
                if self._press.get("collapse") and not (self._press["mods"] & (MOD_SHIFT | MOD_CTRL)):
                    cid = self._press["hit"].clip_id
                    self.select([cid], primary=cid)                # clique sem arrastar num item de multisseleção
            elif st == "BOX_PENDING":
                if not (self._press["mods"] & (MOD_SHIFT | MOD_CTRL)):
                    self.select([], "replace")
            elif st == "BOX":
                pass
        except EditError as exc:
            self.host.status(str(exc))
        finally:
            self._end()

    def mouse_double_click(self, x: float, y: float) -> None:
        hit = self.hit_test(x, y)
        if hit.kind in ("clip", "clip_left", "clip_right") and hit.clip_id:
            self.select([hit.clip_id], primary=hit.clip_id)
            self.host.clip_double_clicked(hit.clip_id)
        elif hit.kind == "lane":
            self.seek(self._snap_time(hit.t, 0))

    def cancel(self) -> None:
        """Esc: descarta o que está em andamento (o modelo nunca foi tocado durante o arraste)."""
        was = self.state != "IDLE"
        self._end()
        if self.ui.tool == "blade" and not was:
            self.ui.tool = "select"
            self.host.set_cursor("arrow")
        self.host.repaint()

    def leave(self) -> None:
        if self.state == "IDLE":
            self.ui.hover = Hit()
            self.host.repaint()

    def _end(self) -> None:
        self.state = "IDLE"
        self.ui.drag = None
        self.ui.marquee = None
        self._press = {}
        self._pan = None
        self.host.set_cursor("arrow" if self.ui.tool == "select" else "cut")
        self.host.repaint()

    # ------------------------------------------------------------------ rolagem e zoom
    def wheel(self, dx: float, dy: float, x: float, y: float, mods: int = 0) -> None:
        """dx/dy em "passos" de roda (positivo = para cima/direita). Ctrl+roda = zoom ancorado no cursor."""
        v = self.view
        if mods & MOD_CTRL:
            v.zoom_at(1.18 ** dy, x, self.p)
        elif (mods & MOD_ALT) or (not (mods & MOD_SHIFT) and v.content_height(self.p) > v.height - v.ruler_h and abs(dy) >= abs(dx)):
            v.scroll_y -= dy * 48
        else:
            v.scroll_x -= (dy if (mods & MOD_SHIFT) or abs(dy) > abs(dx) else dx) * 90
        v.clamp(self.p)
        self.host.view_changed()
        self.host.repaint()

    # ------------------------------------------------------------------ internos do mouse
    def _hover(self, x: float, y: float) -> None:
        h = self.hit_test(x, y)
        cur = {"clip_left": "size_hor", "clip_right": "size_hor", "lane_border": "size_ver", "header_btn": "hand",
               "clip": "cut" if self.ui.tool == "blade" else "arrow"}.get(h.kind, "cut" if (self.ui.tool == "blade" and h.kind == "lane") else "arrow")
        self.host.set_cursor(cur)
        if (h.kind, h.clip_id, h.track_id) != (self.ui.hover.kind, self.ui.hover.clip_id, self.ui.hover.track_id):
            self.ui.hover = h
            self.host.repaint()

    def _snap_time(self, t: float, mods: int) -> float:
        adj, _ = self._snap_edges([t], set(), mods)
        return self.p.settings.snap(max(0.0, t + adj))

    def _toggle_header(self, hit: Hit) -> None:
        tr = self.p.tracks[hit.track_id]
        try:
            if hit.btn == "lock":
                self.e.set_track(tr.id, locked=not tr.locked)
            elif hit.btn == "eye":
                self.e.set_track(tr.id, hidden=not tr.hidden)
            elif hit.btn == "mute":
                self.e.set_track(tr.id, muted=not tr.muted)
            elif hit.btn == "solo":
                self.e.set_track(tr.id, solo=not tr.solo)
        finally:
            self.host.repaint()

    def _blade(self, hit: Hit) -> None:
        t = self._snap_time(hit.t, 0)
        new = self.e.split_at(t, [hit.clip_id])
        self.host.status("Clipe dividido." if new else "Não dá para dividir tão perto da borda do clipe.")
        self.host.repaint()

    def _lane_track_under(self, y: float, kind_of: Clip) -> str:
        lane = self.view.track_at_y(self.p, y)
        if lane and self.e.track_ok(kind_of.kind, lane[0].id) and not lane[0].locked:
            return lane[0].id
        return kind_of.track_id

    def _drag_ids(self) -> list[str]:
        h = self._press["hit"]
        cid = h.clip_id
        return sorted(self.ui.selection) if cid in self.ui.selection else [cid]

    def _move_params(self, c: Clip, x: float, y: float, mods: int):
        """(ids, início do clipe mais à esquerda, faixa alvo, posição bruta do clipe segurado, ponto de snap).
        Usado tanto pela prévia (simulate) quanto pelo commit, então os dois SEMPRE coincidem."""
        ids = self._drag_ids()
        raw = max(0.0, c.start + (x - self._press["x"]) / self.view.px_per_sec)
        adj, snap_t = self._snap_edges([raw, raw + c.duration], set(ids), mods)
        dt = max(0.0, raw + adj) - c.start
        first = min((self.p.clips[i] for i in ids if i in self.p.clips), key=lambda k: (k.start, k.id))
        start_first = max(0.0, first.start + dt)
        track = self._lane_track_under(y, c) if len(ids) == 1 else None
        return ids, start_first, track, raw, snap_t

    def _drag_update(self, x: float, y: float, mods: int) -> None:
        h = self._press["hit"]
        c = self.p.clips.get(h.clip_id)
        if c is None:
            return self.cancel()
        v = self.view
        prev = DragPreview()
        try:
            if self.state == "MOVE":
                ids, start, track, raw, snap_t = self._move_params(c, x, y, mods)
                prev.sim = self.p.simulate(lambda: self.e.move_clips(ids, start, track))
                prev.floating = {c.id: (raw, track or c.track_id)}
                prev.snap_t = snap_t
                new_track = (prev.sim.get(c.id) or {}).get("track_id", c.track_id)
                if new_track != c.track_id or self.p.tracks[c.track_id].magnetic or self.p.tracks[new_track].magnetic:
                    prev.insert_t = (prev.sim.get(c.id) or {}).get("start")
                    prev.insert_track = new_track
            else:
                edge = "left" if h.kind == "clip_left" else "right"
                t = v.x_to_time(x)
                adj, snap_t = self._snap_edges([t], {c.id}, mods)
                prev.sim = self.p.simulate(lambda: self.e.trim_clip(c.id, edge, t + adj))
                prev.snap_t = snap_t
        except EditError as exc:
            prev.valid, prev.message = False, str(exc)
            self.host.status(str(exc))
        self.ui.drag = prev
        self.host.set_cursor("move" if self.state == "MOVE" else "size_hor")
        self.host.repaint()

    def _commit_move(self, x: float, y: float, mods: int) -> None:
        d = self.ui.drag
        if d is None or not d.valid:
            return
        h = self._press["hit"]
        c = self.p.clips.get(h.clip_id)
        if c is None:
            return
        ids, start, track, _raw, _snap = self._move_params(c, x, y, mods)
        self.e.move_clips(ids, start, track)

    def _commit_trim(self, x: float, mods: int) -> None:
        d = self.ui.drag
        if d is None or not d.valid:
            return
        h = self._press["hit"]
        c = self.p.clips.get(h.clip_id)
        if c is None:
            return
        t = self.view.x_to_time(x)
        adj, _ = self._snap_edges([t], {c.id}, mods)
        self.e.trim_clip(c.id, "left" if h.kind == "clip_left" else "right", t + adj)

    def _box_update(self, x: float, y: float) -> None:
        px, py = self._press["x"], self._press["y"]
        x0, x1, y0, y1 = min(px, x), max(px, x), min(py, y), max(py, y)
        self.ui.marquee = (x0, y0, x1, y1)
        hit: list[str] = []
        for tr, ly, lh in self.view.lanes(self.p):
            if ly + lh < y0 or ly > y1:
                continue
            for c in self.p.clips_on(tr.id):
                cx, cy, w, ch = clip_rect(self.view, ly, lh, c)
                if cx <= x1 and cx + w >= x0 and cy <= y1 and cy + ch >= y0:
                    hit.append(c.id)
        mode = "add" if self._press["mods"] & (MOD_SHIFT | MOD_CTRL) else "replace"
        if mode == "add":
            base = self._press.setdefault("base", set(self.ui.selection))
            self.select(base | set(hit), "replace")
        else:
            self.select(hit, "replace")
        self.host.repaint()

    # ================================================================== atalhos / ações
    def action(self, name: str, **kw) -> None:
        p, ui, v = self.p, self.ui, self.view
        try:
            if name == "cancel":
                self.cancel()
            elif name == "split":
                ids = [c.id for c in self.selected_clips() if c.start < ui.playhead < c.end] if ui.selection else None
                new = self.e.split_at(ui.playhead, ids)
                self.host.status("Clipe dividido." if new else "Nenhum clipe sob o cursor para dividir.")
            elif name == "delete":
                ids = list(ui.selection)
                if ids:
                    self.e.delete_clips(ids)
                    self.prune_selection()
            elif name == "duplicate":
                new = self.e.duplicate_clips(list(ui.selection))
                if new:
                    self.select(new, primary=new[0])
            elif name == "select_all":
                self.select(list(p.clips), primary=next(iter(p.clips), ""))
            elif name == "blade":
                ui.tool = "blade" if ui.tool == "select" else "select"
                self.host.set_cursor("cut" if ui.tool == "blade" else "arrow")
            elif name == "toggle_snap":
                ui.snap = not ui.snap
            elif name == "zoom_in":
                v.zoom_at(1.3, v.time_to_x(ui.playhead) if v.header_w <= v.time_to_x(ui.playhead) <= v.width else v.header_w + v.lane_area_w / 2, p)
                self.host.view_changed()
            elif name == "zoom_out":
                v.zoom_at(1 / 1.3, v.time_to_x(ui.playhead) if v.header_w <= v.time_to_x(ui.playhead) <= v.width else v.header_w + v.lane_area_w / 2, p)
                self.host.view_changed()
            elif name == "zoom_fit":
                v.fit(p)
                self.host.view_changed()
            elif name in ("frame_back", "frame_fwd"):
                self.seek(ui.playhead + (1 if name == "frame_fwd" else -1) * p.settings.frame_dur, True)
            elif name in ("second_back", "second_fwd"):
                self.seek(ui.playhead + (1 if name == "second_fwd" else -1) * 1.0, True)
            elif name == "go_start":
                self.seek(0.0, True)
            elif name == "go_end":
                self.seek(max(p.end_time(), p.video_end_time()), True)
            elif name in ("next_cut", "prev_cut"):
                pts = self.e.cut_points()
                eps = p.settings.frame_dur / 2
                if name == "next_cut":
                    nxt = [t for t in pts if t > ui.playhead + eps]
                    self.seek(nxt[0] if nxt else ui.playhead, True)
                else:
                    prv = [t for t in pts if t < ui.playhead - eps]
                    self.seek(prv[-1] if prv else 0.0, True)
        except EditError as exc:
            self.host.status(str(exc))
        self.host.repaint()

    KEYMAP = {"Escape": "cancel", "Delete": "delete", "Backspace": "delete", "s": "split", "n": "toggle_snap", "b": "blade",
              "Left": "frame_back", "Right": "frame_fwd", "Home": "go_start", "End": "go_end", "Up": "prev_cut", "Down": "next_cut"}

    def key_press(self, key: str, mods: int = 0) -> bool:
        """Teclas básicas (o resto vem como atalhos nomeados pela janela principal). True se tratou."""
        if mods & MOD_CTRL:
            m = {"d": "duplicate", "a": "select_all", "=": "zoom_in", "+": "zoom_in", "-": "zoom_out"}.get(key)
        elif (mods & MOD_SHIFT) and key in ("Left", "Right"):
            m = "second_back" if key == "Left" else "second_fwd"
        elif (mods & MOD_SHIFT) and key.lower() == "z":
            m = "zoom_fit"
        else:
            m = self.KEYMAP.get(key)
        if m:
            self.action(m)
            return True
        return False
