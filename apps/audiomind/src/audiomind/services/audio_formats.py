"""Upload audio format policy: what we accept and how we normalize it.

libsndfile 1.2.x (this project's ``soundfile``) reads WAV, MP3, FLAC,
OGG/Opus, AIFF, CAF and W64 directly, so those are stored untouched. The
containers it cannot open (M4A/M4B, raw AAC, WMA) are decoded once with
ffmpeg into a 24-bit PCM WAV, which keeps every downstream reader
(``soundfile``, ``librosa``, pedalboard) on a single code path.

The split is a policy, not an implementation detail: adding a native format
costs nothing, while adding a transcoded one depends on ffmpeg being present.
Both live here so the endpoint and its tests share one source of truth.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

#: Formats ``soundfile``/``librosa`` read without any conversion.
NATIVE_SUFFIXES = frozenset(
    {".wav", ".mp3", ".flac", ".ogg", ".oga", ".opus", ".aif", ".aiff", ".caf", ".w64"}
)

#: Formats that require an ffmpeg decode step into WAV.
TRANSCODE_SUFFIXES = frozenset({".m4a", ".m4b", ".aac", ".wma"})

#: Every suffix accepted by ``POST /upload``.
SUPPORTED_SUFFIXES = NATIVE_SUFFIXES | TRANSCODE_SUFFIXES

#: Human-readable list for error messages (kept in sync with the sets above).
SUPPORTED_FORMATS_TEXT = "WAV, MP3, FLAC, OGG, OPUS, AIFF, CAF, W64, M4A, AAC, WMA"

#: Common Windows install locations, used only when ffmpeg is not on PATH.
_FFMPEG_FALLBACKS = (
    r"C:\ffmpeg\bin\ffmpeg.exe",
    r"C:\ProgramData\chocolatey\bin\ffmpeg.exe",
)

#: Decode timeout. A 4-minute stereo file converts in a couple of seconds;
#: the ceiling exists so a pathological input cannot hang a worker forever.
_TRANSCODE_TIMEOUT_S = 120


class AudioFormatError(RuntimeError):
    """An accepted format could not be normalized (missing ffmpeg, bad bytes)."""


def find_ffmpeg() -> str | None:
    """Return an ffmpeg executable path, or ``None`` when unavailable."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    for candidate in _FFMPEG_FALLBACKS:
        if Path(candidate).exists():
            return candidate
    return None


def is_supported(suffix: str) -> bool:
    """True when ``suffix`` (with the dot) is an accepted upload format."""
    return suffix.lower() in SUPPORTED_SUFFIXES


def needs_transcode(suffix: str) -> bool:
    """True when ``suffix`` must be converted to WAV before downstream reads."""
    return suffix.lower() in TRANSCODE_SUFFIXES


def normalize_upload(source: Path, target: Path) -> Path:
    """Return a path every downstream reader can open.

    Native formats are returned untouched. Transcode formats are converted to
    ``target`` (a ``.wav`` path) and the source is removed.

    Args:
        source: File just streamed to disk, with its original suffix.
        target: Destination ``.wav`` path for the transcoded format.

    Returns:
        ``source`` for native formats, ``target`` after a successful transcode.

    Raises:
        AudioFormatError: ffmpeg is missing or the decode failed.
    """
    if not needs_transcode(source.suffix):
        return source

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise AudioFormatError(
            "This format needs ffmpeg, which is not installed on the server."
        )

    try:
        result = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(source),
                "-vn",
                "-map",
                "0:a:0",
                "-acodec",
                "pcm_s24le",
                str(target),
            ],
            capture_output=True,
            text=True,
            timeout=_TRANSCODE_TIMEOUT_S,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        target.unlink(missing_ok=True)
        raise AudioFormatError(
            f"Could not decode '{source.suffix}' audio: {exc}"
        ) from exc

    if result.returncode != 0 or not target.exists():
        target.unlink(missing_ok=True)
        detail = (result.stderr or "").strip()[-200:]
        raise AudioFormatError(
            f"Could not decode '{source.suffix}' audio"
            + (f": {detail}" if detail else ".")
        )

    source.unlink(missing_ok=True)
    return target
