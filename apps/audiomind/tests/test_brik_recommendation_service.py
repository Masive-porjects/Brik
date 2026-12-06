"""Brik IA recommendation service (Bloque 5, R2): optional LLM wording.

The LLM may only reword the proposal. Any rewrite that changes a number, uses
voseo, drops a sentence or fails outright falls back to the rules' text, with
no error for the user.
"""
import sys

sys.path.insert(0, "src")

import json
from types import SimpleNamespace

import pytest

from audiomind.analysis.recommendation import build_recommendation
from audiomind.analysis.verdict import build_verdict
from audiomind.config import settings
from audiomind.models.audio import AnalysisResult, SessionData
from audiomind.services import brik_recommendation as svc


def _analysis(**overrides) -> AnalysisResult:
    values = dict(
        integrated_lufs=-8.0,
        true_peak_db=0.0,
        dynamic_range_db=8.0,
        spectral_centroid=3000.0,
        tempo_bpm=92.0,
        duration_seconds=210.0,
        sample_rate=44100,
        channels=2,
        detected_genre="hip_hop",
        genre_confidence=0.8,
        crest_factor_db=8.5,
        is_already_mastered=True,
        mastering_confidence=0.9,
    )
    values.update(overrides)
    return AnalysisResult(**values)


def _rec():
    analysis = _analysis()
    return build_recommendation(analysis, build_verdict(analysis, None))


class _Transport:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def turn(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.reply, Exception):
            raise self.reply
        text = self.reply(kwargs) if callable(self.reply) else self.reply
        return SimpleNamespace(text=text, tool_calls=[])


def _sentences(kwargs) -> list[str]:
    return json.loads(kwargs["transcript"][0]["text"])


def test_a_safe_rewrite_replaces_every_sentence_and_marks_the_source():
    rec = _rec()
    transport = _Transport(lambda kw: json.dumps([f"Mira: {s}" for s in _sentences(kw)]))

    polished = svc.polish(rec, transport)

    assert polished.text_source == "llm"
    assert polished.summary == f"Mira: {rec.summary}"
    assert polished.warnings[0].message == f"Mira: {rec.warnings[0].message}"
    # Values never move.
    assert polished.master.model_dump(exclude={"preset_explanation", "target_explanation"}) | {
        "adjustments": None, "notes": None
    } == rec.master.model_dump(exclude={"preset_explanation", "target_explanation"}) | {
        "adjustments": None, "notes": None
    }
    assert [a.delta for a in polished.master.adjustments] == [
        a.delta for a in rec.master.adjustments
    ]
    system = transport.calls[0]["system"]
    assert "sin voseo" in system and "números" in system


def test_a_rewrite_that_changes_a_number_keeps_the_rules_text():
    rec = _rec()
    transport = _Transport(
        lambda kw: json.dumps([s.replace("−14", "−10") for s in _sentences(kw)])
    )
    assert "−14" in rec.summary

    assert svc.polish(rec, transport) == rec


def test_a_rewrite_that_adds_a_number_keeps_the_rules_text():
    rec = _rec()
    transport = _Transport(lambda kw: json.dumps([f"{s} (3 pasos)" for s in _sentences(kw)]))

    assert svc.polish(rec, transport) == rec


def test_a_rewrite_with_voseo_keeps_the_rules_text():
    rec = _rec()
    transport = _Transport(lambda kw: json.dumps([f"Si querés, {s}" for s in _sentences(kw)]))

    assert svc.polish(rec, transport) == rec


def test_a_rewrite_with_a_missing_sentence_keeps_the_rules_text():
    rec = _rec()
    transport = _Transport(lambda kw: json.dumps(_sentences(kw)[:-1]))

    assert svc.polish(rec, transport) == rec


@pytest.mark.parametrize("reply", ["esto no es JSON", RuntimeError("provider down")])
def test_a_broken_or_dead_llm_keeps_the_rules_text(reply):
    rec = _rec()

    assert svc.polish(rec, _Transport(reply)) == rec


def test_no_transport_configured_keeps_the_rules_text(monkeypatch):
    from audiomind.processing import agentic_loop

    def unavailable(**kwargs):
        raise agentic_loop.TransportUnavailableError("no key")

    monkeypatch.setattr(agentic_loop, "default_transport", unavailable)
    rec = _rec()

    assert svc.polish(rec) == rec


def test_recommendation_for_only_calls_the_llm_with_its_flag_on(monkeypatch):
    analysis = _analysis()
    verdict = build_verdict(analysis, None)
    transport = _Transport(lambda kw: json.dumps(_sentences(kw)))

    monkeypatch.setattr(settings, "brik_ai_llm", False)
    off = svc.recommendation_for(
        analysis, verdict, stems_ready=False, spectrum_measured=False, transport=transport
    )
    assert transport.calls == [] and off.text_source == "rules"

    monkeypatch.setattr(settings, "brik_ai_llm", True)
    on = svc.recommendation_for(
        analysis, verdict, stems_ready=False, spectrum_measured=False, transport=transport
    )
    assert len(transport.calls) == 1 and on.text_source == "llm"


def test_both_flags_default_off():
    fields = type(settings).model_fields
    assert fields["brik_ai_recommend"].default is False
    assert fields["brik_ai_llm"].default is False


def test_recommend_for_session_without_analysis_raises():
    session = SessionData(session_id="s", owner_id="u")
    with pytest.raises(svc.AnalysisMissingError):
        svc.recommend_for_session(session)


def test_recommend_for_session_without_the_file_skips_the_spectrum(monkeypatch):
    monkeypatch.setattr(settings, "brik_ai_llm", False)
    session = SessionData(
        session_id="s",
        owner_id="u",
        original_path="/no/such/file.wav",
        analysis=_analysis(
            is_already_mastered=False, crest_factor_db=19.0, dynamic_range_db=14.0
        ),
        stem_r2_keys={"vocals": "k"},
    )

    rec = svc.recommend_for_session(session)

    assert rec.input.spectrum_measured is False
    assert rec.input.stems_ready is True
    assert rec.route == "mix_then_master"
    assert session.verdict is not None
