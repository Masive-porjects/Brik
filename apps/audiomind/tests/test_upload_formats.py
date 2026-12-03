"""Upload format policy: native passthrough plus ffmpeg transcode to WAV.

libsndfile 1.2.x reads WAV, MP3, FLAC, OGG/Opus, AIFF, CAF and W64 directly,
so those uploads are stored byte-for-byte and every downstream reader
(``soundfile``, ``librosa``, pedalboard) opens them without a second code path.
Containers it cannot open (M4A/M4B, AAC, WMA) are decoded once to 24-bit PCM
WAV at ingest, so the rest of the pipeline never has to handle them.

These tests pin both halves of that policy: which suffixes are accepted, what
lands on disk, and the failure contract when the decode cannot happen.
"""

import io
import logging
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, "src")

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from audiomind.api.upload import sessions
from audiomind.config import settings
from audiomind.main import app
from audiomind.services import audio_formats
from audiomind.services.audio_formats import (
    NATIVE_SUFFIXES,
    SUPPORTED_FORMATS_TEXT,
    SUPPORTED_SUFFIXES,
    TRANSCODE_SUFFIXES,
    find_ffmpeg,
    is_supported,
    needs_transcode,
    normalize_upload,
)

client = TestClient(app)

_SR = 8000
_FFMPEG_SR = 44100
_DURATION = 0.2


@pytest.fixture(autouse=True)
def upload_dir(monkeypatch, tmp_path):
    """Isolate storage per test and pin the knobs a developer ``.env`` can flip."""
    target = tmp_path / "uploads"
    target.mkdir()
    monkeypatch.setattr(settings, "upload_dir", target)
    monkeypatch.setattr(settings, "prerender_mode", "on_demand")
    monkeypatch.setattr(settings, "demo_max_duration_seconds", 0.0)
    sessions.clear()
    yield target
    sessions.clear()


@pytest.fixture(autouse=True)
def _stub_background_analysis(monkeypatch):
    """Keep the upload's background analyze pass out of the format contract."""
    analyzer = pytest.importorskip("audiomind.analysis.analyzer")
    monkeypatch.setattr(analyzer, "analyze_audio", lambda _path: None)


def _tone(sample_rate: int = _SR, duration: float = _DURATION) -> np.ndarray:
    t = np.linspace(0, duration, int(sample_rate * duration), endpoint=False)
    return 0.1 * np.sin(2 * np.pi * 220.0 * t)


def _encoded(fmt: str, subtype: str | None = None) -> bytes:
    """Encode a short tone with libsndfile into ``fmt``."""
    buffer = io.BytesIO()
    sf.write(buffer, _tone(), _SR, format=fmt, subtype=subtype)
    return buffer.getvalue()


def _ffmpeg_or_skip() -> str:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        pytest.skip("ffmpeg not available")
    return ffmpeg


def _ffmpeg_encode(ffmpeg: str, tmp_path: Path, suffix: str, codec: str) -> bytes:
    """Encode a tone into a container libsndfile cannot read (m4a/aac/wma)."""
    source = tmp_path / "tone.wav"
    sf.write(source, _tone(_FFMPEG_SR), _FFMPEG_SR)
    target = tmp_path / f"tone{suffix}"
    result = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(source),
            "-acodec",
            codec,
            str(target),
        ],
        capture_output=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    return target.read_bytes()


def _upload(filename: str, payload: bytes, content_type: str = "audio/wav"):
    return client.post("/api/upload", files={"file": (filename, payload, content_type)})


def _only_file(upload_dir: Path) -> Path:
    files = list(upload_dir.iterdir())
    assert len(files) == 1, f"expected one stored file, found {files}"
    return files[0]


# ── Policy (pure functions) ────────────────────────────────────────────


def test_policy_sets_cover_every_accepted_suffix():
    """Spec: accepted = native ∪ transcoded, and the two are disjoint."""
    assert NATIVE_SUFFIXES | TRANSCODE_SUFFIXES == SUPPORTED_SUFFIXES
    assert NATIVE_SUFFIXES.isdisjoint(TRANSCODE_SUFFIXES)
    for suffix in SUPPORTED_SUFFIXES:
        assert suffix.startswith(".")
        assert suffix == suffix.lower()


def test_is_supported_and_needs_transcode_match_the_sets():
    """Spec: classification is case-insensitive and follows the two sets."""
    for suffix in SUPPORTED_SUFFIXES:
        assert is_supported(suffix)
        assert is_supported(suffix.upper())
        assert needs_transcode(suffix) is (suffix in TRANSCODE_SUFFIXES)
    for rejected in (".txt", ".zip", "", ".wav.bak"):
        assert not is_supported(rejected)
        assert not needs_transcode(rejected)


def test_normalize_upload_returns_native_source_untouched(tmp_path):
    """Spec: native formats are never re-encoded."""
    source = tmp_path / "keep.flac"
    source.write_bytes(_encoded("FLAC"))
    target = tmp_path / "keep.wav"

    assert normalize_upload(source, target) == source
    assert source.exists()
    assert not target.exists()


# ── Native formats land on disk unchanged ──────────────────────────────


@pytest.mark.parametrize(
    ("suffix", "fmt", "subtype", "content_type"),
    [
        (".flac", "FLAC", None, "audio/flac"),
        (".ogg", "OGG", "VORBIS", "audio/ogg"),
        (".aiff", "AIFF", None, "audio/aiff"),
    ],
)
@pytest.mark.usefixtures("stub_r2_upload")
def test_native_format_is_stored_untouched(
    upload_dir, suffix, fmt, subtype, content_type
):
    """Spec: a native upload keeps its suffix and stays readable as-is."""
    payload = _encoded(fmt, subtype)
    filename = f"Track{suffix}"

    response = _upload(filename, payload, content_type)

    assert response.status_code == 200
    data = response.json()
    assert data["original_filename"] == filename
    stored = _only_file(upload_dir)
    assert stored.name == f"{data['session_id']}{suffix}"
    assert Path(data["original_path"]).name == stored.name
    assert stored.read_bytes() == payload
    assert sf.info(str(stored)).duration == pytest.approx(_DURATION, abs=0.02)


@pytest.mark.usefixtures("stub_r2_upload")
def test_uppercase_native_suffix_is_accepted_and_lowercased(upload_dir):
    """Spec: format detection is case-insensitive; the stored suffix is lower."""
    response = _upload("LOUD.WAV", _encoded("WAV"), "audio/wav")

    assert response.status_code == 200
    data = response.json()
    assert data["original_filename"] == "LOUD.WAV"
    stored = _only_file(upload_dir)
    assert stored.suffix == ".wav"
    assert Path(data["original_path"]).name == stored.name


# ── Transcode formats become WAV ───────────────────────────────────────


@pytest.mark.usefixtures("stub_r2_upload")
def test_m4a_is_transcoded_to_24bit_wav(upload_dir, tmp_path):
    """Spec: a container libsndfile cannot read lands as 24-bit PCM WAV."""
    ffmpeg = _ffmpeg_or_skip()
    payload = _ffmpeg_encode(ffmpeg, tmp_path, ".m4a", "aac")

    response = _upload("Voice memo.m4a", payload, "audio/mp4")

    assert response.status_code == 200
    data = response.json()
    assert data["original_filename"] == "Voice memo.m4a"
    stored = _only_file(upload_dir)
    assert stored.name == f"{data['session_id']}.wav"
    assert Path(data["original_path"]).name == stored.name
    info = sf.info(str(stored))
    assert info.subtype == "PCM_24"
    assert info.duration == pytest.approx(_DURATION, abs=0.05)


def test_transcode_rejects_payload_ffmpeg_cannot_decode(upload_dir, caplog):
    """Spec: undecodable bytes fail the upload and leave no file behind.

    P0-3.4.8: the 422 names the refused format (that is what the client can
    act on) but never the absolute temp path or ffmpeg's own stderr. Those
    stay in the internal log.
    """
    _ffmpeg_or_skip()

    with caplog.at_level(logging.WARNING, logger="audiomind.services.audio_formats"):
        response = _upload("broken.m4a", b"this is not audio", "audio/mp4")

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert ".m4a" in detail
    assert str(upload_dir) not in detail, "the public detail must not carry a path"
    assert "Error opening input files" not in detail, "ffmpeg stderr is internal"
    assert "Error opening input files" in caplog.text, "the diagnostic must be logged"
    assert list(upload_dir.iterdir()) == []


def test_missing_ffmpeg_rejects_transcode_format_with_422(upload_dir, monkeypatch):
    """Spec: without ffmpeg a transcode format is refused, not silently kept."""
    monkeypatch.setattr(audio_formats, "find_ffmpeg", lambda: None)

    response = _upload("song.m4a", b"\x00" * 64, "audio/mp4")

    assert response.status_code == 422
    assert "ffmpeg" in response.json()["detail"]
    assert list(upload_dir.iterdir()) == []


# ── Unsupported formats ────────────────────────────────────────────────


def test_unsupported_format_is_rejected_and_leaves_nothing(upload_dir):
    """Spec: the 400 names the accepted formats and stores no partial file."""
    response = _upload("notes.txt", b"hello", "text/plain")

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "Unsupported format" in detail
    assert SUPPORTED_FORMATS_TEXT in detail
    assert list(upload_dir.iterdir()) == []
    assert sessions == {}
