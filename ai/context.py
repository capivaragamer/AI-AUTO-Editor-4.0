"""Refinamento de CONTEXTO com IA local (Ollama / Qwen 2.5): entende o que a transcrição quer dizer.

A IA local NÃO substitui os detectores: ela só ajusta (limitado a ±15 pontos), reclassifica e reescreve o motivo
com base no contexto falado. Se o Ollama não estiver disponível, tudo continua funcionando só com os detectores.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from ai.ollama import OllamaClient, OllamaError
from analysis.moments import CATEGORY_LABELS, relevance_of
from app.tasks import CancelToken
from editor.model import Moment

log = logging.getLogger("aae.context")

SYSTEM = ("Você é um editor de vídeos de gameplay brasileiro. Avalie trechos de um vídeo de jogo. Responda SOMENTE em JSON. "
          "Seja objetivo e use português do Brasil.")
MAX_ADJUST = 15.0


@dataclass
class RefineStats:
    asked: int = 0
    changed: int = 0
    failed: int = 0
    skipped_reason: str = ""


def _prompt(batch: list[Moment]) -> str:
    cats = ", ".join(CATEGORY_LABELS)
    lines = []
    for m in batch:
        ev = "; ".join((m.audio_evidence + m.visual_evidence)[:3]) or "sem evidência forte de áudio/imagem"
        txt = (m.transcript or "(sem transcrição)")[:420]
        lines.append(f'- id={m.id} | {m.start:.0f}s–{m.end:.0f}s | categoria_atual={m.category} | nota={m.score:.0f} | evidências: {ev} | fala: {txt}')
    return (
        "Trechos de um vídeo de gameplay (jogos como Battlefield, Call of Duty, GTA). Para cada trecho, decida se ele rende um bom momento "
        "para um vídeo de melhores momentos (ação, humor, reação, algo inesperado, fala com contexto).\n"
        f"Categorias possíveis: {cats}.\n"
        'Responda: {"itens":[{"id":"...","categoria":"uma das categorias","ajuste":número de -15 a 15,"motivo":"frase curta explicando por quê"}]}\n\n'
        + "\n".join(lines))


class ContextRefiner:
    def __init__(self, client: OllamaClient, batch: int = 6, max_moments: int = 48, gate=None) -> None:
        self.client, self.batch, self.max_moments, self.gate = client, batch, max_moments, gate
        if gate is not None:
            gate.register_unloader("ollama", client.unload)

    def refine(self, moments: list[Moment], token: CancelToken | None = None, progress=None) -> RefineStats:
        st = RefineStats()
        if not self.client.available():
            st.skipped_reason = "Ollama não está rodando."
            return st
        if not self.client.has_model():
            st.skipped_reason = f"O modelo {self.client.model} não está instalado no Ollama."
            return st
        cand = sorted([m for m in moments if m.score >= 25 or m.transcript], key=lambda m: -m.score)[: self.max_moments]
        valid = {k: k for k in CATEGORY_LABELS}
        ctx = self.gate.use("ollama") if self.gate else None
        if ctx:
            ctx.__enter__()
        try:
            for i in range(0, len(cand), self.batch):
                if token:
                    token.check()
                batch = cand[i:i + self.batch]
                st.asked += len(batch)
                try:
                    data = self.client.generate_json(_prompt(batch), SYSTEM, token=token)
                except OllamaError as exc:
                    log.warning("Ollama falhou: %s", exc)
                    st.failed += len(batch)
                    continue
                by_id = {m.id: m for m in batch}
                items = (data or {}).get("itens", []) if isinstance(data, dict) else []
                for it in items if isinstance(items, list) else []:
                    if not isinstance(it, dict):
                        continue
                    m = by_id.get(str(it.get("id", "")))
                    if not m:
                        continue
                    changed = False
                    try:
                        adj = max(-MAX_ADJUST, min(MAX_ADJUST, float(it.get("ajuste", 0))))
                    except (TypeError, ValueError):
                        adj = 0.0
                    if adj:
                        m.score = round(max(1.0, min(99.0, m.score + adj)), 1)
                        m.relevance = relevance_of(m.score)
                        changed = True
                    cat = str(it.get("categoria", "")).strip().lower()
                    if cat in valid and cat != m.category:
                        m.category, changed = cat, True
                    why = str(it.get("motivo", "")).strip()
                    if 8 <= len(why) <= 220:
                        m.reason = why[0].upper() + why[1:] + (" (análise de contexto pela IA local)" if "IA local" not in why else "")
                        changed = True
                    st.changed += int(changed)
                if progress:
                    progress(min(1.0, (i + self.batch) / max(1, len(cand))))
        finally:
            if ctx:
                ctx.__exit__(None, None, None)
        return st
