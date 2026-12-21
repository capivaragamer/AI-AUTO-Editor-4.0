"""Refinamento visual local com Qwen3-VL via Ollama.

O detector clássico continua sendo a primeira etapa. Este módulo só revisa
momentos ambíguos, usando alguns quadros com timestamps, e nunca substitui
silenciosamente os sinais originais.
"""
from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ai.ollama import OllamaClient, OllamaError
from analysis.moments import CATEGORY_LABELS, relevance_of
from app.tasks import CancelToken
from cache.manager import CacheManager
from editor.model import MediaRef, Moment
from media import ffmpeg_tools as ff

log = logging.getLogger("aae.vision")

SYSTEM = (
    "Você é um analista visual de vídeos de gameplay. Analise SOMENTE o que está visível "
    "nos quadros fornecidos. Não invente tiros, explosões, mortes ou veículos fora da imagem. "
    "Responda exclusivamente em JSON válido, em português do Brasil."
)


@dataclass
class VisionStats:
    asked: int = 0
    changed: int = 0
    failed: int = 0
    skipped_reason: str = ""
    thinking_asked: int = 0
    thinking_used: int = 0


def _prompt(moment: Moment, times: list[float]) -> str:
    categories = ", ".join(CATEGORY_LABELS)
    stamps = ", ".join(f"{t:.2f}s" for t in times)
    return (
        "São quadros sequenciais de um mesmo trecho de gameplay, na ordem apresentada. "
        f"Trecho: {moment.start:.2f}s até {moment.end:.2f}s. Quadros em: {stamps}. "
        f"Categoria detectada pelos sinais locais: {moment.category}; nota: {moment.score:.1f}. "
        f"Evidências visuais anteriores: {'; '.join(moment.visual_evidence[-4:]) or 'nenhuma'}. "
        f"Evidências de áudio: {'; '.join(moment.audio_evidence[:3]) or 'nenhuma'}. "
        f"Transcrição: {(moment.transcript or 'sem fala reconhecida')[:240]}. "
        f"Categorias permitidas: {categories}. "
        "Decida se a imagem confirma, contradiz ou não esclarece a classificação. "
        "Não classifique música, HUD, tela de carregamento ou fala comum como ação. "
        "Não conclua que houve tiro apenas por haver uma arma na tela. "
        "Use a categoria erro somente quando houver uma falha de gameplay visível e clara, "
        "como queda/morte do jogador, colisão ou capotamento, queda de aeronave, manobra frustrada, "
        "erro evidente de direção ou tentativa que deu errado. Não chame uma derrota normal, "
        "uma explosão normal ou uma cena de combate de erro sem contexto visual suficiente. "
        "Diferencie humor/risada de erro: uma falha pode ser engraçada, mas não presuma risada sem evidência. "
        "Se não houver evidência visual suficiente, mantenha a categoria atual e ajuste 0. "
        "Retorne {\"id\":\"...\",\"categoria\":\"...\",\"ajuste\":-10 a 10,"
        "\"confianca\":0 a 1,\"evidencia\":\"descrição objetiva curta\","
        "\"motivo\":\"justificativa curta\"}. "
        f"id={moment.id}"
    )


class VisionRefiner:
    def __init__(self, client: OllamaClient, gate=None, max_moments: int = 10, thinking_client: OllamaClient | None = None) -> None:
        self.client = client
        self.thinking_client = thinking_client
        self.gate = gate
        self.max_moments = max(1, int(max_moments))
        if gate is not None:
            gate.register_unloader("ollama_vision", client.unload)
            if thinking_client is not None:
                gate.register_unloader("ollama_thinking", thinking_client.unload)

    @staticmethod
    def _frames(media: MediaRef, moment: Moment, work: Path) -> tuple[list[Path], list[float]]:
        duration = max(0.0, moment.end - moment.start)
        offsets = (0.2, 0.5, 0.8)
        times = sorted({min(max(0.0, media.duration - 0.05), max(0.0, moment.start + duration * f)) for f in offsets})
        files: list[Path] = []
        valid_times: list[float] = []
        for i, stamp in enumerate(times):
            out = work / f"frame_{i:02d}.jpg"
            ff.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", f"{stamp:.3f}", "-i", media.path,
                    "-frames:v", "1", "-vf", "scale=960:-2:flags=fast_bilinear", "-q:v", "4", str(out)], timeout=45)
            if out.is_file() and out.stat().st_size > 0:
                files.append(out)
                valid_times.append(stamp)
        return files, valid_times

    @staticmethod
    def _select_candidates(moments: list[Moment], limit: int) -> list[Moment]:
        """Reserva parte do orçamento visual para eventos fortes que a pontuação pode não explicar.

        A revisão continua limitada para proteger tempo e VRAM: aproximadamente 1/3
        para erros/eventos com evidência específica e o restante para casos ambíguos.
        """
        eligible = [m for m in moments if m.user_status != "discarded"]
        target_categories = {"erro", "combate", "acao", "inesperado", "tensao"}
        evidence_terms = (
            "colisão", "capot", "veículo", "carro", "aeronave", "avião",
            "queda", "morte", "kill", "acidente", "impacto",
        )

        def has_target_evidence(moment: Moment) -> bool:
            text = " ".join([
                str(moment.reason or ""),
                str(moment.event_type or ""),
                *[str(x) for x in moment.audio_evidence],
                *[str(x) for x in moment.visual_evidence],
            ]).casefold()
            return any(term in text for term in evidence_terms)

        targeted = [m for m in eligible if m.category in target_categories or has_target_evidence(m)]
        ambiguous = [m for m in eligible if 22 <= m.score <= 82 and m not in targeted]
        targeted.sort(key=lambda m: (
            0 if m.category == "erro" else 1 if has_target_evidence(m) else 2,
            -m.score,
        ))
        ambiguous.sort(key=lambda m: abs(m.score - 52))

        limit = max(1, int(limit))
        target_budget = min(len(targeted), max(1, limit // 3))
        selected = targeted[:target_budget]
        selected.extend(ambiguous[:max(0, limit - len(selected))])
        if len(selected) < limit:
            selected.extend(targeted[target_budget:target_budget + (limit - len(selected))])
        return selected[:limit]

    def refine(self, media: MediaRef, moments: list[Moment], cache: CacheManager,
               token: CancelToken | None = None, progress: Callable[[float], None] | None = None) -> VisionStats:
        stats = VisionStats()
        if not self.client.available():
            stats.skipped_reason = "Ollama não está rodando."
            return stats
        if not self.client.has_model():
            stats.skipped_reason = f"O modelo visual {self.client.model} não está instalado."
            return stats

        # Reserva chamadas para eventos fortes (erros/acidentes/veículos/aeronaves)
        # e usa o restante para casos ambíguos. O limite mantém VRAM e tempo previsíveis.
        candidates = self._select_candidates(moments, self.max_moments)
        if not candidates:
            stats.skipped_reason = "Nenhum momento ambíguo para revisão visual."
            return stats

        thinking_ready = bool(self.thinking_client and self.thinking_client.available() and self.thinking_client.has_model())
        gate_ctx = self.gate.use("ollama_vision") if self.gate else None
        if gate_ctx:
            gate_ctx.__enter__()
        work = cache.tmp_dir()
        try:
            for index, moment in enumerate(candidates):
                if token:
                    token.check()
                stats.asked += 1
                try:
                    frames, times = self._frames(media, moment, work)
                    if len(frames) < 2:
                        stats.failed += 1
                        continue
                    data = self.client.generate_json_with_images(_prompt(moment, times), frames, SYSTEM, keep_alive="90s", num_ctx=4096)
                    item = (data or {}).get("item", data or {})
                    if not isinstance(item, dict) or str(item.get("id", "")) != moment.id:
                        stats.failed += 1
                        continue
                    # O Thinking só entra quando o Instruct não resolveu com confiança:
                    # mantém custo/VRAM baixos e evita carregar dois modelos simultaneamente.
                    try:
                        first_conf = max(0.0, min(1.0, float(item.get("confianca", 0.0))))
                    except (TypeError, ValueError):
                        first_conf = 0.0
                    if thinking_ready and (first_conf < 0.68 or not str(item.get("evidencia", "")).strip()):
                        stats.thinking_asked += 1
                        thinking_ctx = self.gate.use("ollama_thinking") if self.gate else None
                        if thinking_ctx:
                            thinking_ctx.__enter__()
                        try:
                            second = self.thinking_client.generate_json_with_images(
                                _prompt(moment, times) + " Esta é uma segunda análise de raciocínio: seja conservador e explique a evidência temporal.",
                                frames, SYSTEM, keep_alive="90s", num_ctx=4096)
                            second_item = (second or {}).get("item", second or {})
                            if isinstance(second_item, dict) and str(second_item.get("id", "")) == moment.id:
                                try:
                                    second_conf = max(0.0, min(1.0, float(second_item.get("confianca", 0.0))))
                                except (TypeError, ValueError):
                                    second_conf = 0.0
                                if second_conf >= first_conf:
                                    item = second_item
                                    stats.thinking_used += 1
                        finally:
                            if thinking_ctx:
                                thinking_ctx.__exit__(None, None, None)
                    changed = False
                    category = str(item.get("categoria", "")).strip().lower()
                    if category in CATEGORY_LABELS and category != moment.category:
                        # A visão não pode apagar uma classificação de fala apoiada por transcrição.
                        if not (category == "fala" and not moment.transcript and not moment.speech_evidence):
                            moment.category = category
                            changed = True
                    try:
                        adjustment = max(-10.0, min(10.0, float(item.get("ajuste", 0))))
                    except (TypeError, ValueError):
                        adjustment = 0.0
                    if adjustment:
                        moment.score = round(max(1.0, min(99.0, moment.score + adjustment)), 1)
                        moment.relevance = relevance_of(moment.score)
                        changed = True
                    evidence = str(item.get("evidencia", "")).strip()
                    reason = str(item.get("motivo", "")).strip()
                    if 8 <= len(evidence) <= 180:
                        note = f"Qwen3-VL (quadros): {evidence}"
                        if note not in moment.visual_evidence:
                            moment.visual_evidence.append(note)
                            changed = True
                    if 8 <= len(reason) <= 220:
                        moment.reason = reason[0].upper() + reason[1:] + " (revisão visual local)"
                        changed = True
                    try:
                        confidence = max(0.0, min(1.0, float(item.get("confianca", moment.confidence))))
                        moment.confidence = round(0.7 * moment.confidence + 0.3 * confidence, 2)
                    except (TypeError, ValueError):
                        pass
                    stats.changed += int(changed)
                except Exception as exc:  # noqa: BLE001
                    log.warning("Revisão visual falhou no momento %s: %s", moment.id, exc)
                    stats.failed += 1
                finally:
                    for frame in work.glob("frame_*.jpg"):
                        frame.unlink(missing_ok=True)
                if progress:
                    progress((index + 1) / len(candidates))
        finally:
            shutil.rmtree(work, ignore_errors=True)
            if gate_ctx:
                gate_ctx.__exit__(None, None, None)
        return stats
