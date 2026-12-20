"""Paleta da timeline (extraída da imagem de referência: azul-marinho, azul elétrico, verde/roxo nas faixas de áudio)."""
C = {
    "bg": "#030820", "lane_a": "#06102E", "lane_b": "#050D28", "lane_line": "#0D1F5C",
    "ruler_bg": "#040B26", "ruler_text": "#9DB0E6", "tick": "#2A3F80", "tick_minor": "#17275C",
    "header_bg": "#050E2E", "header_text": "#EAF0FF", "header_sub": "#7F93D0", "header_line": "#10236B",
    "v1": "#2A5CF0", "v2": "#6D3BD9", "v3": "#2B7FFF", "image": "#0FA37F", "text": "#D99A00",
    "a1": "#2F7BFF", "a2": "#17C47F", "a3": "#8A5CFF", "wave_bg": "#0A1A55",
    "selected": "#FFFFFF", "hover": "#7FB5FF", "accent": "#38A8FF",
    "playhead": "#FF2D5A", "snap": "#FFD34D", "warn": "#FFB020", "muted": "#59658F", "ghost": "#8FC2FF",
    "clip_text": "#F4F7FF", "pin": "#FFD34D", "invalid": "#FF4D4D", "marquee": "#38A8FF",
}


def clip_color(kind: str, role: str, track_id: str) -> str:
    if kind == "audio":
        return {"music": C["a2"], "sfx": C["a3"], "original": C["a1"]}.get(role, C["a1"])
    if kind == "image":
        return C["image"]
    if kind == "text":
        return C["text"]
    return {"V1": C["v1"], "V2": C["v2"]}.get(track_id, C["v3"])
