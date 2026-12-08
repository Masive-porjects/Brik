"""A master after a wide mix throttles its per-band stereo imaging.

``_adapt_spatial_for_mix_context`` wrote ``stereo_imaging_width_high`` and
``stereo_imaging_width_mid``, fields MasteringParameters does not have, so the
master of a mix wider than 1.15 with stereo imaging on raised ValueError
instead of narrowing (found in Bloque 6 while measuring the stereo collapse).
"""

from __future__ import annotations

import numpy as np
import soundfile as sf

from audiomind.models.audio import MasteringParameters
from audiomind.processing.engine import process_audio


def test_a_wide_mix_with_stereo_imaging_on_is_mastered(tmp_path) -> None:
    sr = 44100
    rng = np.random.default_rng(5)
    sf.write(tmp_path / "in.wav", rng.standard_normal((sr * 4, 2)) * 0.1, sr)
    params = MasteringParameters(
        target_lufs_db=-14.0,
        stereo_imaging_enabled=True,
        stereo_imaging_mid_width=1.1,
        stereo_imaging_high_width=1.3,
    )

    result = process_audio(
        tmp_path / "in.wav",
        tmp_path / "out.wav",
        params,
        mix_metadata={"applied_spatial_width": 1.45, "mix_status": "completed"},
    )

    assert (tmp_path / "out.wav").exists()
    assert result["integrated_lufs"] < 0
