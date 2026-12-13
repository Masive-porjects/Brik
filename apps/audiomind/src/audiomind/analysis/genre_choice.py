"""The genre the user picked, applied to an analysis.

The detector (``analyzer._detect_genre``) is rule-based and can mislabel a
track (an electronic song read as reggaeton). The user may correct it: the
picked genre replaces ``detected_genre`` with full confidence, so every stage
that reads the genre (auto EQ, mix, verdict, recommendation) follows it, and
the detector's guess is kept aside so ``"auto"`` can restore it.
"""

from __future__ import annotations

from audiomind.models.audio import AnalysisResult


def apply_genre_choice(
    analysis: AnalysisResult | None, genre: str | None
) -> AnalysisResult | None:
    """``analysis`` with ``genre`` in charge, or with the detector's guess back.

    ``genre=None`` means "auto": the detector's genre and confidence return.
    Never mutates ``analysis``; returns it unchanged when there is nothing to do.
    """
    if analysis is None:
        return None
    if analysis.genre_source == "user":
        auto_genre = analysis.auto_genre or "other"
        auto_confidence = analysis.auto_genre_confidence or 0.0
    else:
        auto_genre = analysis.detected_genre
        auto_confidence = analysis.genre_confidence
    if genre is None:
        if analysis.genre_source == "detected":
            return analysis
        return analysis.model_copy(
            update={
                "detected_genre": auto_genre,
                "genre_confidence": auto_confidence,
                "genre_source": "detected",
                "auto_genre": None,
                "auto_genre_confidence": None,
            }
        )
    return analysis.model_copy(
        update={
            "detected_genre": genre,
            "genre_confidence": 1.0,
            "genre_source": "user",
            "auto_genre": auto_genre,
            "auto_genre_confidence": auto_confidence,
        }
    )
