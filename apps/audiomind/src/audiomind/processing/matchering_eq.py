"""Matchering spectral clone — optional reference-based EQ matching.

Provides an isolated helper to blend the source audio's spectral profile
toward a reference track using the matchering library. The entire module is
wrapped in a try/except ImportError so the backend never fails if matchering
is not installed. When unavailable or on any runtime error, it falls back
transparently returning the source audio unchanged.
"""
from __future__ import annotations

import numpy as np

try:
    import matchering as mg
    MATCHERING_AVAILABLE = True
except ImportError:
    MATCHERING_AVAILABLE = False


def apply_matchering_clone(
    source_audio: np.ndarray,
    sr: int,
    reference_audio: np.ndarray,
    intensity: float = 0.7,
) -> np.ndarray:
    """Apply spectral matching toward a reference track using matchering.

    This function clones the spectral balance (tonal profile) of the reference
    onto the source audio, blended by ``intensity``. The result preserves the
    source's dynamics and transient character while adopting the reference's
    spectral envelope.

    Args:
        source_audio: Source audio array (channels, samples) or (samples,).
        sr: Sample rate in Hz.
        reference_audio: Reference audio array (channels, samples) or (samples,).
        intensity: Blend factor in [0.0, 1.0]. 0.0 = source unchanged,
            1.0 = full matchering clone. Default 0.7 for commercial blend.

    Returns:
        Audio array with spectral matching applied, same shape and dtype as
        source_audio. Returns source_audio unchanged if matchering is not
        installed, if inputs are invalid, or if processing fails.
    """
    # Guard: matchering not available
    if not MATCHERING_AVAILABLE:
        return source_audio

    # Guard: validate inputs
    if source_audio.size == 0 or reference_audio.size == 0:
        return source_audio

    # Ensure 2D (channels, samples)
    src = np.asarray(source_audio)
    ref = np.asarray(reference_audio)

    if src.ndim == 1:
        src = src[np.newaxis, :]
    if ref.ndim == 1:
        ref = ref[np.newaxis, :]

    # Match channel count (use min channels)
    n_ch = min(src.shape[0], ref.shape[0])
    src = src[:n_ch]
    ref = ref[:n_ch]

    # Match length (trim to shorter)
    n_samples = min(src.shape[1], ref.shape[1])
    src = src[:, :n_samples]
    ref = ref[:, :n_samples]

    if n_samples == 0:
        return source_audio

    try:
        # matchering expects float32, mono or stereo, writes to file
        # We'll use a temporary file approach.

        import tempfile
        import soundfile as sf

        with tempfile.TemporaryDirectory() as tmpdir:
            src_path = f"{tmpdir}/source.wav"
            ref_path = f"{tmpdir}/reference.wav"
            out_path = f"{tmpdir}/matched.wav"

            # Write source and reference as float32 WAV
            sf.write(src_path, src.T, sr, subtype="FLOAT")
            sf.write(ref_path, ref.T, sr, subtype="FLOAT")

            # Run matchering
            mg.process(
                target=src_path,
                reference=ref_path,
                results=[mg.pcm24(out_path)],
            )

            # Read result
            matched, _ = sf.read(out_path, dtype="float32")
            matched = matched.T  # (channels, samples)

            # Blend by intensity
            if matched.shape == src.shape:
                blended = src * (1.0 - intensity) + matched * intensity
                # Ensure same dtype as input
                return blended.astype(source_audio.dtype).reshape(source_audio.shape)

    except Exception:
        # Any error (file IO, matchering internals, shape mismatch) -> fallback
        pass

    return source_audio


def apply_matchering_clone_from_path(
    source_audio: np.ndarray,
    sr: int,
    reference_path: str,
    intensity: float = 0.7,
) -> np.ndarray:
    """Convenience wrapper that loads reference from a file path.

    Args:
        source_audio: Source audio array (channels, samples) or (samples,).
        sr: Sample rate in Hz.
        reference_path: Path to reference audio file.
        intensity: Blend factor in [0.0, 1.0].

    Returns:
        Audio array with spectral matching applied, or source_audio on failure.
    """
    if not MATCHERING_AVAILABLE:
        return source_audio

    try:
        import soundfile as sf
        reference_audio, ref_sr = sf.read(reference_path, dtype="float32")
        reference_audio = reference_audio.T  # (channels, samples)

        # Resample reference if needed (simple path: require same SR)
        if ref_sr != sr:
            # Could resample here, but for now just return source
            return source_audio

        return apply_matchering_clone(source_audio, sr, reference_audio, intensity)
    except Exception:
        return source_audio