"""A master's LUFS retry keeps the mix data (Bloque 5C, A2).

The first attempt of a mix master reads ``mix_metadata`` (spatial width, side
energy, stem LUFS, texture recipe). The single LUFS retry called the engine
without it, so a retry that won delivered a master that ignored the mix.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from audiomind.api import mastering


def test_the_retry_reads_the_same_mix_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []

    def fake_process_audio(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        Path(kwargs["output_path"]).write_bytes(b"retry")
        return {"integrated_lufs": -14.1, "output_path": str(kwargs["output_path"])}

    monkeypatch.setattr(mastering, "process_audio", fake_process_audio)
    monkeypatch.setattr(
        mastering,
        "validate_master",
        lambda *_a, **_k: {"issues": [{"metric": "lufs"}]},
    )
    metadata = {"stem_lufs": {"vocals": -18.0}, "applied_spatial_width": 1.1}
    output = tmp_path / "master.wav"
    output.write_bytes(b"first")

    result, retried = mastering._retry_once_on_lufs_miss(
        result={"integrated_lufs": -16.6, "output_path": str(output)},
        session=None,  # type: ignore[arg-type]
        params=None,  # type: ignore[arg-type]
        output_path=output,
        preset_entry={"target_lufs": -14.0},
        progress_cb=lambda _p: None,
        master_input=mastering.MasterInput("mix", "mix.wav", metadata),
        analysis=None,
    )

    assert retried is True
    assert len(calls) == 1
    assert calls[0]["mix_metadata"] == metadata
    assert calls[0]["input_path"] == "mix.wav"
    assert result["integrated_lufs"] == -14.1
