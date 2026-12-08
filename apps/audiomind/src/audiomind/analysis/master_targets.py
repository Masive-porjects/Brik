"""Master loudness targets by genre and destination (Bloque 6 Q3).

Behind ``MASTER_GENRE_TARGETS``: the proposal's target comes from the genre
and the destination instead of the preset alone, and urban genres can ask for
a louder master. The true-peak ceiling stays codec-safe: the engine still
lowers it through ``truepeak.compute_codec_safe_ceiling`` for loud, dense
masters; this module only sets the user ceiling.

The louder option protects the transients: it is offered only at the level
the track reaches with at most ``LOUD_LIMITING_BUDGET_DB`` of estimated peak
limiting (the lift it needs minus the room its peaks have under the ceiling,
read from the analysis of the input).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

Destination = Literal["streaming", "club", "cd"]

#: Streaming: urban and electronic hold their punch a little over the -14
#: normalisation; acoustic and jazz stay at it; classical keeps its range
#: at Apple Music's -16.
STREAMING_TARGET: Final[dict[str, float]] = {
    "hip_hop": -12.0,
    "reggaeton": -12.0,
    "electronic": -12.0,
    "metal": -12.0,
    "pop": -13.0,
    "rock": -13.0,
    "jazz": -14.0,
    "acoustic": -14.0,
    "classical": -16.0,
}
#: Club systems play without normalisation and without lossy codecs.
CLUB_TARGET: Final[dict[str, float]] = {
    "electronic": -8.0,
    "hip_hop": -9.0,
    "reggaeton": -9.0,
    "metal": -9.0,
}
CLUB_DEFAULT = -10.0
CD_TARGET: Final[dict[str, float]] = {
    "jazz": -13.0,
    "acoustic": -13.0,
    "classical": -14.0,
}
CD_DEFAULT = -11.0
CEILING_DB: Final[dict[str, float]] = {"streaming": -1.0, "club": -0.3, "cd": -0.3}

#: The louder option: urban genres only, -8 if the track tolerates it, else -9.
URBAN_GENRES: Final[frozenset[str]] = frozenset({"hip_hop", "reggaeton"})
LOUD_STEPS: Final[tuple[float, ...]] = (-8.0, -9.0)
LOUD_LIMITING_BUDGET_DB = 4.0


@dataclass(frozen=True)
class MasterTarget:
    target_lufs: float
    ceiling_db: float
    destination: Destination
    explanation: str


def _fmt(value: float) -> str:
    from audiomind.analysis.recommendation import fmt  # lazy: it imports us

    return fmt(value)


def estimated_limiting_db(target: float, lufs: float, peak_db: float, ceiling_db: float) -> float:
    """dB the limiter would take off the peaks to lift ``lufs`` to ``target``."""
    return (target - lufs) - (ceiling_db - peak_db)


def _base(genre: str, destination: Destination, fallback: float) -> float:
    if destination == "club":
        return CLUB_TARGET.get(genre, CLUB_DEFAULT)
    if destination == "cd":
        return CD_TARGET.get(genre, CD_DEFAULT)
    return STREAMING_TARGET.get(genre, fallback)


def _base_text(target: float, destination: Destination) -> str:
    if destination == "club":
        return (
            f"Objetivo de {_fmt(target)} LUFS para club: los equipos de club no "
            "normalizan el volumen, así que el master llega más fuerte."
        )
    if destination == "cd":
        return f"Objetivo de {_fmt(target)} LUFS para CD o descarga, sin normalización."
    if target <= -14.0:
        return (
            f"Objetivo de {_fmt(target)} LUFS para streaming: el nivel al que las "
            "plataformas normalizan; este género conserva así su dinámica."
        )
    return (
        f"Objetivo de {_fmt(target)} LUFS para streaming: un poco por encima de la "
        "normalización de las plataformas, para conservar pegada en este género."
    )


def master_target(
    genre: str,
    destination: Destination,
    *,
    louder: bool,
    lufs: float,
    peak_db: float,
    fallback: float = -14.0,
) -> MasterTarget:
    """The target, ceiling and the sentence that explains them. Pure."""
    ceiling = CEILING_DB[destination]
    base = _base(genre, destination, fallback)
    text = _base_text(base, destination)
    if not louder:
        return MasterTarget(base, ceiling, destination, text)
    if genre not in URBAN_GENRES:
        return MasterTarget(
            base,
            ceiling,
            destination,
            text + " La opción más fuerte es para géneros urbanos (hip-hop, reguetón).",
        )
    for step in LOUD_STEPS:
        if step <= base:
            break
        if estimated_limiting_db(step, lufs, peak_db, ceiling) <= LOUD_LIMITING_BUDGET_DB:
            return MasterTarget(
                step,
                ceiling,
                destination,
                f"Más fuerte: objetivo de {_fmt(step)} LUFS, el nivel que la pista "
                "alcanza sin aplastar sus transitorios. Spotify y YouTube lo bajarán "
                f"a {_fmt(-14.0)} LUFS al reproducirlo; en otros lugares sonará más fuerte.",
            )
    return MasterTarget(
        base,
        ceiling,
        destination,
        text
        + f" No subimos a {_fmt(LOUD_STEPS[-1])} LUFS: haría falta limitar más de "
        f"{_fmt(LOUD_LIMITING_BUDGET_DB)} dB y se perderían los transitorios.",
    )
