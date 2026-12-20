"""Pontos de corte INTELIGENTES: nunca começar/terminar no meio de uma palavra e nunca cortar uma ação em andamento."""
from __future__ import annotations

import bisect

import numpy as np

from analysis.signals_audio import BIN
from analysis.speech import SpeechResult


class BoundaryRefiner:
    """Callable (media_id, start, end) -> (start, end), usado pelo planejador de montagem."""

    def __init__(self, speech: dict[str, SpeechResult | None] | None = None, act: dict[str, np.ndarray | None] | None = None,
                 durations: dict[str, float] | None = None) -> None:
        self.speech = speech or {}
        self.act = act or {}
        self.durations = durations or {}
        self._words: dict[str, tuple[list, list]] = {}

    # ------------------------------------------------------------------ fala
    def _word_index(self, mid: str):
        if mid not in self._words:
            ws, utt = [], []
            sp = self.speech.get(mid)
            if sp:
                for s in sp.segments:
                    utt.append((s.start, s.end))
                    ws += [(w.start, w.end) for w in s.words]
            ws.sort()
            utt.sort()
            self._words[mid] = (ws, utt)
        return self._words[mid]

    @staticmethod
    def _pauses(ws: list[tuple[float, float]], lo: float, hi: float, min_gap: float = 0.22) -> list[float]:
        """Centros das pausas entre palavras dentro de [lo, hi]: lugares naturais para cortar."""
        out = []
        for (a0, a1), (b0, b1) in zip(ws, ws[1:]):
            if b0 - a1 >= min_gap and lo <= (a1 + b0) / 2 <= hi:
                out.append((a1 + b0) / 2)
        return out

    @staticmethod
    def _clear(ws: list[tuple[float, float]], t: float, outward: str) -> float:
        """Garante que `t` não cai DENTRO de nenhuma palavra: se cair, vai para a borda (para trás se for início, para frente se for fim)."""
        i = bisect.bisect_right(ws, (t, float("inf"))) - 1
        for k in (i, i + 1):
            if 0 <= k < len(ws) and ws[k][0] < t < ws[k][1]:
                return ws[k][0] if outward == "start" else ws[k][1]
        return t

    def _pad_start(self, ws, w0: float, pad: float) -> float:
        i = bisect.bisect_left(ws, (w0, -1.0))
        prev_end = ws[i - 1][1] if i > 0 else w0 - pad
        return max(w0 - pad, (prev_end + w0) / 2 if prev_end < w0 else w0)

    def _pad_end(self, ws, w1: float, pad: float) -> float:
        i = bisect.bisect_right(ws, (w1, float("inf")))
        nxt = ws[i][0] if i < len(ws) else w1 + pad
        return min(w1 + pad, (w1 + nxt) / 2 if nxt > w1 else w1)

    def _speech_start(self, mid: str, t: float) -> float:
        ws, utt = self._word_index(mid)
        for w0, w1 in ws:                                   # dentro de uma palavra: volta ao começo dela (com respiro limitado à pausa)
            if w0 < t < w1:
                return self._clear(ws, self._pad_start(ws, w0, 0.12), "start")
        for u0, u1 in utt:
            if u0 < t < u1:                                 # no meio de uma fala
                if t - u0 <= 1.6:
                    return self._clear(ws, self._pad_start(ws, u0, 0.15), "start")
                p = self._pauses(ws, t - 1.2, t + 0.6)
                if p:
                    return min(p, key=lambda x: abs(x - t))
                return self._clear(ws, t, "start")
        return t

    def _speech_end(self, mid: str, t: float) -> float:
        ws, utt = self._word_index(mid)
        for w0, w1 in ws:
            if w0 < t < w1:
                return self._clear(ws, self._pad_end(ws, w1, 0.15), "end")
        for u0, u1 in utt:
            if u0 < t < u1:
                if u1 - t <= 1.9:
                    return self._clear(ws, self._pad_end(ws, u1, 0.2), "end")
                p = self._pauses(ws, t - 0.6, t + 1.2)
                if p:
                    return min(p, key=lambda x: abs(x - t))
                return self._clear(ws, t, "end")
        return t

    # ------------------------------------------------------------------ ação
    def _act_start(self, mid: str, t: float) -> float:
        act = self.act.get(mid)
        if act is None or len(act) == 0:
            return t
        i = min(len(act) - 1, max(0, int(t / BIN)))
        if act[i] < 0.5:
            return t
        steps = 0
        while i > 0 and act[i] >= 0.3 and steps < int(2.0 / BIN):
            i -= 1
            steps += 1
        return i * BIN

    def _act_end(self, mid: str, t: float) -> float:
        act = self.act.get(mid)
        if act is None or len(act) == 0:
            return t
        i = min(len(act) - 1, max(0, int(t / BIN)))
        if act[i] < 0.5:
            return t
        steps = 0
        while i < len(act) - 1 and act[i] >= 0.3 and steps < int(2.5 / BIN):
            i += 1
            steps += 1
        return (i + 1) * BIN

    def __call__(self, mid: str, start: float, end: float) -> tuple[float, float]:
        # fala e ação podem puxar o início para trás (nunca para frente além de 0,3 s) e o fim para frente
        s_sp, s_act = self._speech_start(mid, start), self._act_start(mid, start)
        e_sp, e_act = self._speech_end(mid, end), self._act_end(mid, end)
        s = min(s_sp, s_act)
        if s > start:                                        # corte de fala para dentro: só se for pequeno
            s = min(s, start + 0.6)
        e = max(e_sp, e_act)
        if e < end:
            e = max(e, end - 0.6)
        ws, _ = self._word_index(mid)
        if ws:                                               # a combinação com a ação pode ter empurrado para dentro de uma palavra
            s, e = self._clear(ws, s, "start"), self._clear(ws, e, "end")
        dur = self.durations.get(mid)
        s = max(0.0, s)
        if dur:
            e = min(e, dur)
        return s, max(e, s + 0.5)
