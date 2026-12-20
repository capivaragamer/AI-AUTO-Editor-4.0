"""Estado de INTERFACE da timeline (seleção, playhead, ferramenta, arraste em andamento). Sem Qt, sem armazenar nada da montagem:
a montagem mora só no modelo (editor/model.py)."""
from __future__ import annotations

from dataclasses import dataclass, field

MOD_SHIFT, MOD_CTRL, MOD_ALT = 1, 2, 4
BTN_LEFT, BTN_RIGHT, BTN_MIDDLE = 1, 2, 4


@dataclass
class Hit:
    kind: str = "none"          # ruler | header | header_btn | clip | clip_left | clip_right | lane | lane_border | playhead | none
    track_id: str = ""
    clip_id: str = ""
    t: float = 0.0
    btn: str = ""               # mute | lock | eye | solo
    derived: bool = False       # item "áudio original" derivado de um clipe da V1


@dataclass
class DragPreview:
    """Resultado SIMULADO (idêntico ao que será aplicado ao soltar o mouse)."""
    sim: dict = field(default_factory=dict)           # clip_id -> dict do clipe depois da operação (inclui os que deslocam)
    floating: dict = field(default_factory=dict)      # clip_id -> (start_t, track_id) seguindo o cursor
    snap_t: float | None = None
    insert_t: float | None = None                     # marcador de inserção (faixa magnética)
    insert_track: str = ""
    valid: bool = True
    message: str = ""


@dataclass
class UIState:
    playhead: float = 0.0
    selection: set = field(default_factory=set)
    primary: str = ""
    snap: bool = True
    tool: str = "select"                              # select | blade
    hover: Hit = field(default_factory=Hit)
    drag: DragPreview | None = None
    marquee: tuple | None = None                      # (x0, y0, x1, y1) em pixels do widget
    show_waveforms: bool = True
    show_thumbs: bool = True
