"""MIR (key, chords, sections) — focused tests on synthetic audio.

Why this module exists
----------------------
``analyze_audio`` is on the hot path of every upload, every mastering job,
each of the four stems inside ``mix_engine`` and the agent loop. Music
information (key, chords, sections) is opt-in enrichment, so it lives in its
own entry point (``audiomind.analysis.mir``) and is exercised here against
signals whose ground truth we built ourselves.

What is pinned:

- A C-Am-F-G progression must report C major.
- An Am-Dm-Em-Am progression must report A minor (the relative-major trap:
  the first progression's chroma aggregate also supports A minor, so the
  second one deliberately emphasizes A).
- Triad labels must come back as chord segments.
- Two blocks with clearly different energy must split into at least two
  sections, and the loud one must be the chorus.
- Silence must be honest: no invented key, no invented chords, no crash.
- Sub-second audio must not crash.
- The HTTP surface must exist at the coordinate the frontend will call.
"""

from __future__ import annotations

import sys

sys.path.insert(0, "src")

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from audiomind.analysis.mir import (
    analyze_music_signal,
    detect_chords,
    detect_key,
    detect_sections,
)
from audiomind.main import app
from audiomind.models.audio import SessionData

SR = 22050

client = TestClient(app)

# Equal-tempered roots around middle C.
_PITCH_HZ = {
    "C": 261.63,
    "C#": 277.18,
    "D": 293.66,
    "D#": 311.13,
    "E": 329.63,
    "F": 349.23,
    "F#": 369.99,
    "G": 392.00,
    "G#": 415.30,
    "A": 440.00,
    "A#": 466.16,
    "B": 493.88,
}

_SEMITONE = 2 ** (1.0 / 12.0)


def _triad(root: str, quality: str, duration: float, amp: float = 0.22) -> np.ndarray:
    """Sustained triad with a 120 BPM pulse so beat tracking has onsets."""
    t = np.linspace(0.0, duration, int(SR * duration), endpoint=False)
    intervals = (0, 4, 7) if quality == "maj" else (0, 3, 7)
    base = _PITCH_HZ[root]
    y = np.zeros_like(t)
    for semitones in intervals:
        y += amp * np.sin(2 * np.pi * base * (_SEMITONE**semitones) * t)
    phase = (t % 0.5) / 0.5
    return y * (0.55 + 0.45 * np.exp(-phase * 8.0))


def _progression(chords: list[tuple[str, str]], seconds: float) -> np.ndarray:
    return np.concatenate([_triad(root, quality, seconds) for root, quality in chords])


_C_MAJOR_PROGRESSION = [("C", "maj"), ("A", "min"), ("F", "maj"), ("G", "maj")]
_A_MINOR_PROGRESSION = [("A", "min"), ("D", "min"), ("E", "min"), ("A", "min")]


def test_c_major_progression_reports_c_major():
    y = _progression(_C_MAJOR_PROGRESSION, 2.0)
    info = analyze_music_signal(y, SR)
    assert info.key.key_name == "C major"
    assert info.key.mode == "major"
    assert info.key.tonic_pc == 0
    assert info.key.confidence > 0.0


def test_a_minor_progression_reports_a_minor():
    y = _progression(_A_MINOR_PROGRESSION, 2.0)
    info = analyze_music_signal(y, SR)
    assert info.key.key_name == "A minor"
    assert info.key.mode == "minor"
    assert info.key.tonic_pc == 9


def test_chords_are_segmented_for_a_triad_progression():
    y = _progression(_C_MAJOR_PROGRESSION, 2.0)
    info = analyze_music_signal(y, SR)
    labels = {segment.label for segment in info.chords}
    assert "C" in labels
    assert "Am" in labels
    # Segments are ordered, contiguous and inside the track.
    assert info.chords[0].start_s == 0.0
    for previous, current in zip(info.chords, info.chords[1:], strict=False):
        assert current.start_s == previous.end_s
    assert info.chords[-1].end_s == round(info.duration_seconds, 3)


def test_two_energy_blocks_split_into_sections_with_a_chorus():
    quiet = _triad("C", "maj", 4.0, amp=0.08)
    loud = _triad("C", "maj", 4.0, amp=0.45)
    y = np.concatenate([quiet, loud, quiet, loud])

    info = analyze_music_signal(y, SR)

    assert len(info.sections) >= 2
    assert info.sections[0].start_s == 0.0
    assert info.sections[-1].end_s == round(info.duration_seconds, 3)
    assert any(section.role == "chorus" for section in info.sections)
    # The loud blocks carry more energy than the quiet ones.
    loudest = max(info.sections, key=lambda section: section.energy_db)
    quietest = min(info.sections, key=lambda section: section.energy_db)
    assert loudest.energy_db > quietest.energy_db


def test_silence_is_honest():
    info = analyze_music_signal(np.zeros(SR * 2, dtype=np.float32), SR)
    assert info.key.key_name == "unknown"
    assert info.key.confidence == 0.0
    assert info.chords == []
    assert len(info.sections) == 1
    assert info.sections[0].role == "silence"


def test_sub_second_audio_does_not_crash():
    t = np.linspace(0.0, 0.4, int(SR * 0.4), endpoint=False)
    y = 0.2 * np.sin(2 * np.pi * 440.0 * t)
    info = analyze_music_signal(y, SR)
    assert info.duration_seconds == 0.4
    assert info.key.key_name in {"unknown", "A minor", "A major", "F# minor", "F# major"}


def test_helpers_accept_precomputed_chroma_contract():
    """The three detectors are importable and independently usable."""
    y = _progression(_C_MAJOR_PROGRESSION, 2.0)
    import librosa

    chroma = librosa.feature.chroma_cqt(y=y, sr=SR, hop_length=512)
    cens = librosa.feature.chroma_cens(C=chroma, hop_length=512)

    assert detect_key(chroma).key_name == "C major"
    assert detect_chords(y, SR, cens)
    assert detect_sections(y, SR, cens, duration=float(len(y) / SR))


def test_music_info_endpoint_returns_key(tmp_path, monkeypatch):
    from audiomind.api.upload import sessions

    y = _progression(_C_MAJOR_PROGRESSION, 2.0)
    path = tmp_path / "progression.wav"
    sf.write(str(path), y, SR)

    session_id = "mir-endpoint-session"
    monkeypatch.setitem(
        sessions,
        session_id,
        SessionData(session_id=session_id, original_path=str(path)),
    )

    response = client.get(f"/api/session/{session_id}/music-info")

    assert response.status_code == 200
    body = response.json()
    assert body["key"]["key_name"] == "C major"
    assert body["chords"]
    assert body["sections"]


def test_music_info_endpoint_404_for_unknown_session():
    response = client.get("/api/session/does-not-exist/music-info")
    assert response.status_code == 404
