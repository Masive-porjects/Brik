"""Bloque 6, Q1: the 4- vs 6-stem evaluation script (scripts/stems_6s_eval.py)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "stems_6s_eval.py"
SR = 44100


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("stems_6s_eval", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ev = _load()


def _sine(freq: float, gain: float, seconds: float = 2.0) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    mono = gain * np.sin(2 * np.pi * freq * t)
    return np.stack([mono, mono], axis=1)


def test_run_child_reports_its_time_and_peak_memory() -> None:
    code = "import time; b = bytearray(200 * 1024 * 1024); time.sleep(1.0)"
    seconds, peak_mb = ev.run_child([sys.executable, "-c", code])
    assert seconds >= 0.9
    assert peak_mb >= 150


def test_run_child_raises_on_a_failed_child() -> None:
    with pytest.raises(RuntimeError, match="exit 3"):
        ev.run_child([sys.executable, "-c", "import sys; sys.exit(3)"])


def test_shares_and_reconstruction_of_a_perfect_split() -> None:
    bass, vocals = _sine(100, 0.4), _sine(3000, 0.2)
    mix = bass + vocals
    shares = ev.stem_shares({"bass": bass, "vocals": vocals})
    assert shares["bass"] == pytest.approx(80.0, abs=0.5)
    assert sum(shares.values()) == pytest.approx(100.0, abs=0.01)
    assert ev.reconstruction_snr_db(mix, {"bass": bass, "vocals": vocals}) > 60
    lossy = {"bass": bass, "vocals": vocals * 0.5}
    assert ev.reconstruction_snr_db(mix, lossy) < 20


def _fake_split(audio_path: Path, out_dir: Path, model: str) -> tuple[float, float]:
    audio, _ = sf.read(audio_path, always_2d=True)
    names = ev.MODELS[model]
    out_dir.mkdir(parents=True, exist_ok=True)
    for i, name in enumerate(names):
        share = np.zeros_like(audio) if i else audio  # all in the first stem
        sf.write(out_dir / f"{name}.wav", share, SR)
    return (2.0 if model == "htdemucs" else 3.0), (900.0 if model == "htdemucs" else 1400.0)


def test_evaluate_compares_both_models_per_song(tmp_path: Path) -> None:
    song = tmp_path / "song.wav"
    sf.write(song, _sine(220, 0.3), SR)
    report = ev.evaluate([song], tmp_path / "work", split=_fake_split)

    row = report["songs"]["song.wav"]
    assert set(row) == {"htdemucs", "htdemucs_6s"}
    assert set(row["htdemucs_6s"]["shares_pct"]) == {
        "vocals", "drums", "bass", "guitar", "piano", "other"
    }
    assert row["htdemucs"]["seconds"] == 2.0
    assert row["htdemucs_6s"]["peak_mb"] == 1400.0
    assert row["htdemucs"]["realtime_factor"] == pytest.approx(1.0, abs=0.01)  # 2 s / 2 s
    summary = report["summary"]
    assert summary["time_ratio_6s_over_4"] == pytest.approx(1.5)
    assert summary["peak_mb"] == {"htdemucs": 900.0, "htdemucs_6s": 1400.0}


def test_main_writes_json_and_markdown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    song = tmp_path / "src" / "a.wav"
    song.parent.mkdir()
    sf.write(song, _sine(220, 0.3), SR)
    monkeypatch.setattr(ev, "split_with", _fake_split)
    out = tmp_path / "report"
    assert ev.main(["--source", str(song.parent), "--work", str(tmp_path / "w"),
                    "--report", str(out)]) == 0
    data = json.loads((out / "stems_6s_eval.json").read_text(encoding="utf-8"))
    assert "a.wav" in data["songs"]
    assert "| a.wav |" in (out / "stems_6s_eval.md").read_text(encoding="utf-8")
