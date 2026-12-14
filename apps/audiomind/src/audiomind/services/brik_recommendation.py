"""Brik IA recommendation service (Bloque 5, R2).

Wraps the pure rules (``analysis.recommendation``) with the two things a pure
function cannot do:

* read the session: its analysis, its stems and, when the original is on disk,
  the per-band spectrum the spectral rules need;
* optionally let an LLM REWORD the proposal's sentences. Only when
  ``BRIK_AI_LLM`` is on and a transport is configured, and only the wording:
  :func:`polish` rejects any rewrite that changes, adds or drops a number, so
  every value the user reads still comes from the rules. Any failure keeps the
  rules' own text and never reaches the user as an error.
"""
from __future__ import annotations

import json
import logging
import re
from collections import Counter
from pathlib import Path
from typing import Any

from audiomind.analysis.key import KeyEstimate, estimate_key
from audiomind.analysis.recommendation import build_recommendation
from audiomind.analysis.verdict import build_verdict
from audiomind.config import settings
from audiomind.models.audio import AnalysisResult, AudioVerdict, SessionData
from audiomind.models.brik import BrikRecommendation, Destination, MixState

logger = logging.getLogger(__name__)

#: Longest sentence a rewrite may return (the models cap every text at 400).
MAX_TEXT_CHARS = 400

POLISH_SYSTEM_PROMPT = (
    "Eres Brik, el asistente de mezcla y mastering de BrikMasterStudio. Recibes una lista "
    "JSON de frases en español que explican una propuesta de mastering. "
    "Reescribe cada frase para que suene natural y cercana, en español latino "
    "neutro, sin voseo (usa tú). Reglas estrictas: conserva EXACTAMENTE todos "
    "los números, con sus signos y unidades; no agregues números nuevos; no "
    "agregues recomendaciones; una frase de salida por cada frase de entrada, "
    "en el mismo orden; cada frase de 400 caracteres como máximo. Responde "
    "SOLO con una lista JSON de strings."
)

_NUMBER = re.compile(r"[−+\-]?\d+(?:[.,]\d+)?")
_VOSEO = re.compile(
    r"\b(querés|podés|tenés|sabés|hacé|elegí|probá|mirá|fijate|reformulás|vos)\b",
    re.IGNORECASE,
)


def recommend_enabled() -> bool:
    """``BRIK_AI_RECOMMEND``: the recommendation feature is on."""
    return bool(settings.brik_ai_recommend)


def llm_enabled() -> bool:
    """``BRIK_AI_LLM``: the optional LLM wording is on (off by default)."""
    return bool(settings.brik_ai_llm)


def _numbers(text: str) -> Counter[float]:
    values: Counter[float] = Counter()
    for match in _NUMBER.findall(text):
        normalized = match.replace("−", "-").replace(",", ".").lstrip("+")
        values[round(float(normalized), 3)] += 1
    return values


def _text_slots(data: dict[str, Any]) -> list[tuple[list[Any], str]]:
    """Every user-facing sentence of a dumped proposal, as (path, text)."""
    slots: list[tuple[list[Any], str]] = [
        (["summary"], data["summary"]),
        (["master", "preset_explanation"], data["master"]["preset_explanation"]),
        (["master", "target_explanation"], data["master"]["target_explanation"]),
    ]
    for i, item in enumerate(data["master"]["adjustments"]):
        slots.append((["master", "adjustments", i, "explanation"], item["explanation"]))
    for i, item in enumerate(data["master"]["notes"]):
        slots.append((["master", "notes", i, "explanation"], item["explanation"]))
    for i, item in enumerate(data["warnings"]):
        slots.append((["warnings", i, "message"], item["message"]))
    if data.get("mix"):
        slots.append((["mix", "auto_balance_explanation"], data["mix"]["auto_balance_explanation"]))
        for i, item in enumerate(data["mix"]["stem_trims"]):
            slots.append((["mix", "stem_trims", i, "explanation"], item["explanation"]))
    return slots


def _set(data: dict[str, Any], path: list[Any], value: str) -> None:
    node: Any = data
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value


def _parse_list(text: str) -> list[Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        cleaned = cleaned[cleaned.find("[") :]
    start, end = cleaned.find("["), cleaned.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("no JSON list in the reply")
    parsed = json.loads(cleaned[start : end + 1])
    if not isinstance(parsed, list):
        raise ValueError("the reply is not a list")
    return parsed


def rewrite_is_safe(original: str, rewritten: Any) -> bool:
    """A rewrite keeps every number, stays short and avoids voseo."""
    if not isinstance(rewritten, str):
        return False
    text = rewritten.strip()
    if not text or len(text) > MAX_TEXT_CHARS:
        return False
    if _VOSEO.search(text):
        return False
    return _numbers(text) == _numbers(original)


def polish(rec: BrikRecommendation, transport: Any | None = None) -> BrikRecommendation:
    """Let the LLM reword the proposal. Returns ``rec`` unchanged on any failure.

    All or nothing: if any single sentence fails :func:`rewrite_is_safe`, the
    whole proposal keeps the rules' wording, so a proposal never mixes voices.
    """
    try:
        if transport is None:
            from audiomind.processing import agentic_loop

            transport = agentic_loop.default_transport()
        data = rec.model_dump(mode="json")
        slots = _text_slots(data)
        turn = transport.turn(
            phase="phase1",
            system=POLISH_SYSTEM_PROMPT,
            transcript=[
                {
                    "role": "user",
                    "text": json.dumps([text for _, text in slots], ensure_ascii=False),
                }
            ],
            tools=[],
        )
        rewritten = _parse_list(turn.text or "")
        if len(rewritten) != len(slots):
            raise ValueError(f"{len(rewritten)} sentences for {len(slots)}")
        for (path, original), candidate in zip(slots, rewritten, strict=True):
            if not rewrite_is_safe(original, candidate):
                raise ValueError(f"unsafe rewrite of {path}")
            _set(data, path, candidate.strip())
        data["text_source"] = "llm"
        return BrikRecommendation.model_validate(data)
    except Exception as exc:  # noqa: BLE001 -- the rules' text is always valid
        logger.warning("Brik IA wording fell back to the rules' text (%s)", exc)
        return rec


def recommendation_for(
    analysis: AnalysisResult,
    verdict: AudioVerdict,
    *,
    stems_ready: bool,
    spectrum_measured: bool,
    transport: Any | None = None,
    band_energies_db: list[float] | None = None,
    genre_override: str | None = None,
    mix_state_override: MixState | None = None,
    key: KeyEstimate | None = None,
    instruments: list[str] | None = None,
    destination: Destination | None = None,
    louder: bool = False,
) -> BrikRecommendation:
    """The rules' proposal, reworded by the LLM only when ``BRIK_AI_LLM`` is on."""
    rec = build_recommendation(
        analysis,
        verdict,
        stems_ready=stems_ready,
        spectrum_measured=spectrum_measured,
        band_energies_db=band_energies_db,
        genre_override=genre_override,
        mix_state_override=mix_state_override,
        key=key,
        instruments=instruments,
        destination=destination,
        louder=louder,
    )
    if llm_enabled():
        rec = polish(rec, transport)
    return rec


class AnalysisMissingError(LookupError):
    """The session has no analysis yet: there is nothing to recommend from."""


def _instruments(session: SessionData) -> list[str]:
    """The stems that carry sound, from the last mix's ``stem_presence``."""
    mix_analysis = getattr(session, "mix_analysis", None) or {}
    presence = mix_analysis.get("stem_presence") if isinstance(mix_analysis, dict) else None
    if not isinstance(presence, dict):
        return []
    return [stem for stem in ("drums", "bass", "vocals", "other") if presence.get(stem)]


def recommend_for_session(
    session: SessionData,
    *,
    transport: Any | None = None,
    genre: str | None = None,
    mix_state: MixState | None = None,
    destination: Destination | None = None,
    louder: bool = False,
) -> BrikRecommendation:
    """Build (and keep on the session) the verdict, then the proposal.

    The spectrum is measured from the original on disk when it is there; when
    it is not (a container restarted since the upload), the proposal still
    ships from the loudness metrics, without the spectral adjustments, and says
    so through ``input.spectrum_measured``.
    """
    analysis = session.analysis
    if analysis is None:
        raise AnalysisMissingError("the session has no analysis yet")

    bands: list[float] | None = None
    key: KeyEstimate | None = None
    path = session.original_path
    if path and Path(path).exists():
        from audiomind.services.agent_jobs import _band_energies

        bands = _band_energies(path, analysis.sample_rate)
        key = estimate_key(path)

    verdict = build_verdict(analysis, bands)
    session.verdict = verdict
    return recommendation_for(
        analysis,
        verdict,
        stems_ready=bool(session.stem_r2_keys),
        spectrum_measured=bands is not None,
        transport=transport,
        band_energies_db=bands,
        genre_override=genre,
        mix_state_override=mix_state,
        key=key,
        instruments=_instruments(session),
        destination=destination,
        louder=louder,
    )
