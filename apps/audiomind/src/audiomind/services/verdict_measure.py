"""Shared measurements for the routing verdict.

The routing decision (``analysis.verdict.build_verdict``) is a pure function of
an already-measured :class:`AnalysisResult`. Two callers need to obtain that
measurement for a session that may not have been analyzed yet — the agent job
and the album negotiation — so the decode lives here once instead of being
duplicated.

Heavy imports (librosa, numpy, the analyzer) are late-bound on purpose: this
module is imported by API routers that must stay light at FastAPI startup.
"""

from __future__ import annotations

import logging

from audiomind.models.audio import AnalysisResult, SessionData

logger = logging.getLogger(__name__)


def measure_band_energies(
    input_path: str, sample_rate: int
) -> list[float] | None:
    """Per-band levels of the ORIGINAL, or ``None`` when they cannot be read.

    ``None`` (not ``[]``) on failure, because the two mean different things to
    ``build_verdict``: ``None`` = "the spectrum was not measured", so the verdict
    carries no deficiencies; an empty list would claim a measurement that came
    back empty. The verdict still ships -- the ROUTE never depends on the
    spectrum, so a decode failure here must not cost the user the decision.
    """
    try:
        import librosa
        import numpy as np

        from audiomind.analysis.analyzer import (
            TARGET_BANDS_HZ,
            analyze_band_energies,
        )

        y, sr = librosa.load(input_path, sr=None, mono=True)
        sr = int(sr) if sr else sample_rate
        return analyze_band_energies(np.asarray(y), sr, list(TARGET_BANDS_HZ))
    except Exception as exc:  # noqa: BLE001 -- the verdict must still ship
        logger.warning(
            "No se pudo medir el espectro de %s (%s); el veredicto viaja sin "
            "carencias por banda.",
            input_path,
            exc,
        )
        return None


def analyze_original(session: SessionData) -> AnalysisResult:
    """Measure the session's original file with the full analyzer.

    Heavy (librosa decode + features): callers run it on the DSP executor.
    Raises on undecodable files; callers handle that per track.
    """
    from audiomind.analysis.analyzer import analyze_audio

    return analyze_audio(str(session.original_path))
