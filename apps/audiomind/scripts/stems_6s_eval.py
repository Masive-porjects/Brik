"""4 vs 6 stems (Bloque 6, Q1): time, peak memory and separation quality.

Separates every song of the bench with the product's model (``htdemucs``,
4 stems) and with ``htdemucs_6s`` (adds guitar and piano), each in a child
process exactly like production (``audiomind.processing.demucs_worker``, same
precision and thread cap as the Container), and measures:

* wall time and the child's peak resident memory (polled with psutil);
* how the energy splits between stems (how much is left in "other");
* reconstruction: the stems summed back against the original (SNR, dB);
* bleed: ``quality_bench.bleed_estimate`` (energy of a stem under another).

    python scripts/stems_6s_eval.py --source DIR --work DIR --report DIR

Results are cached per song and model under ``--work`` (a cut run resumes).
Times on this machine are not the Container's: the report gives the 6s/4
ratio, which carries over, next to the absolute numbers.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np

MODELS: dict[str, tuple[str, ...]] = {
    "htdemucs": ("vocals", "drums", "bass", "other"),
    "htdemucs_6s": ("vocals", "drums", "bass", "guitar", "piano", "other"),
}
_POLL_S = 0.05


def _bench() -> Any:
    """``scripts/quality_bench.py`` (shared readers and bleed estimate)."""
    path = Path(__file__).resolve().parent / "quality_bench.py"
    spec = importlib.util.spec_from_file_location("quality_bench", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_child(cmd: Sequence[str], timeout_s: float = 3600) -> tuple[float, float]:
    """Run ``cmd``; return (seconds, peak resident MB of it and its children)."""
    import psutil

    started = time.perf_counter()
    child = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    proc = psutil.Process(child.pid)
    peak = 0
    while child.poll() is None:
        try:
            rss = proc.memory_info().rss + sum(
                c.memory_info().rss for c in proc.children(recursive=True)
            )
            peak = max(peak, rss)
        except psutil.Error:
            pass  # the child is exiting
        if time.perf_counter() - started > timeout_s:
            child.kill()
            raise TimeoutError(f"{cmd[0]} timed out after {timeout_s}s")
        time.sleep(_POLL_S)
    seconds = time.perf_counter() - started
    stderr = child.stderr.read() if child.stderr else ""
    if child.returncode != 0:
        tail = "\n".join(stderr.strip().splitlines()[-6:])
        raise RuntimeError(f"child failed (exit {child.returncode}):\n{tail}")
    return round(seconds, 2), round(peak / 2**20, 1)


Split = Callable[[Path, Path, str], tuple[float, float]]


def split_with(audio_path: Path, out_dir: Path, model: str) -> tuple[float, float]:
    """The production child process, with the Container's precision and threads."""
    from audiomind.config import settings

    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as scratch:
        cmd = [
            sys.executable, "-m", "audiomind.processing.demucs_worker",
            str(audio_path.resolve()), str(out_dir.resolve()), model,
            settings.demucs_precision, str(Path(scratch) / "result.json"),
            str(settings.demucs_threads),
        ]
        return run_child(cmd, timeout_s=settings.demucs_timeout_seconds)


def stem_shares(stems: dict[str, np.ndarray]) -> dict[str, float]:
    """Each stem's share of the summed stem energy, in %."""
    energy = {name: float(np.sum(np.square(a))) for name, a in stems.items()}
    total = sum(energy.values())
    return {name: round(100.0 * e / total, 2) if total else 0.0 for name, e in energy.items()}


def reconstruction_snr_db(original: np.ndarray, stems: dict[str, np.ndarray]) -> float:
    """Original vs the stems summed back (dB): how much the split lost or added."""
    n = min([original.shape[0], *(a.shape[0] for a in stems.values())])
    summed = sum(a[:n] for a in stems.values())
    residual = original[:n] - summed
    signal = float(np.sum(np.square(original[:n])))
    noise = float(np.sum(np.square(residual)))
    return round(10 * np.log10(signal / noise), 1) if noise > 0 else 120.0


def _stems_of(out_dir: Path, model: str, read: Callable[[Path], Any]) -> dict[str, Any]:
    return {name: read(out_dir / f"{name}.wav") for name in MODELS[model]
            if (out_dir / f"{name}.wav").exists()}


def _as_rate(audio: np.ndarray, sr: int, target: int) -> np.ndarray:
    if sr == target:
        return audio
    import librosa

    return np.asarray(librosa.resample(audio.T, orig_sr=sr, target_sr=target)).T


def evaluate(songs: list[Path], work: Path, split: Split = split_with) -> dict[str, Any]:
    bench = _bench()
    report: dict[str, Any] = {"songs": {}}
    for song in songs:
        original, sr = bench.read_audio(song)
        duration = original.shape[0] / sr
        row: dict[str, Any] = {}
        for model in MODELS:
            out_dir = work / model / bench._slug(song.stem)
            timing_file = out_dir / "_timing.json"
            if timing_file.exists():
                seconds, peak_mb = json.loads(timing_file.read_text(encoding="utf-8"))
            else:
                seconds, peak_mb = split(song, out_dir, model)
                out_dir.mkdir(parents=True, exist_ok=True)
                timing_file.write_text(json.dumps([seconds, peak_mb]), encoding="utf-8")
            loaded = _stems_of(out_dir, model, bench.read_audio)
            stem_sr = next(iter(loaded.values()))[1]
            stems = {name: a for name, (a, _) in loaded.items()}
            reference = _as_rate(original, sr, stem_sr)
            if reference.shape[1] != next(iter(stems.values())).shape[1]:
                reference = np.repeat(reference.mean(axis=1, keepdims=True),
                                      next(iter(stems.values())).shape[1], axis=1)
            row[model] = {
                "seconds": seconds,
                "peak_mb": peak_mb,
                "realtime_factor": round(seconds / duration, 2),
                "shares_pct": stem_shares(stems),
                "reconstruction_snr_db": reconstruction_snr_db(reference, stems),
                "bleed": bench.bleed_estimate(stems, stem_sr),
            }
            print(f"{song.name} {model}: {seconds}s, {peak_mb} MB", flush=True)
        report["songs"][song.name] = row
    report["summary"] = _summary(report["songs"])
    return report


def _mean(values: list[float]) -> float | None:
    return round(float(np.mean(values)), 2) if values else None


def _summary(songs: dict[str, Any]) -> dict[str, Any]:
    rows = list(songs.values())
    ratios = [r["htdemucs_6s"]["seconds"] / r["htdemucs"]["seconds"] for r in rows
              if r["htdemucs"]["seconds"] > 0]
    return {
        "songs": len(rows),
        "time_ratio_6s_over_4": _mean(ratios),
        "realtime_factor": {m: _mean([r[m]["realtime_factor"] for r in rows]) for m in MODELS},
        "peak_mb": {m: max((r[m]["peak_mb"] for r in rows), default=None) for m in MODELS},
        "bleed_pct": {m: _mean([r[m]["bleed"]["overall_pct"] for r in rows]) for m in MODELS},
        "other_share_pct": {m: _mean([r[m]["shares_pct"].get("other", 0.0) for r in rows])
                            for m in MODELS},
        "guitar_piano_share_pct": _mean([
            r["htdemucs_6s"]["shares_pct"].get("guitar", 0.0)
            + r["htdemucs_6s"]["shares_pct"].get("piano", 0.0) for r in rows
        ]),
        "reconstruction_snr_db": {m: _mean([r[m]["reconstruction_snr_db"] for r in rows])
                                  for m in MODELS},
    }


def write_report(report: dict[str, Any], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "stems_6s_eval.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = ["# 4 vs 6 stems", "",
             "| Song | Model | Time s | x realtime | Peak MB | Other % | Guitar % | Piano % | "
             "Bleed % | Recon. SNR dB |", "|" + "---|" * 10]
    for song, row in report["songs"].items():
        for model, r in row.items():
            shares = r["shares_pct"]
            lines.append(
                f"| {song} | {model} | {r['seconds']} | {r['realtime_factor']} | {r['peak_mb']} | "
                f"{shares.get('other', 0.0)} | {shares.get('guitar', '—')} | "
                f"{shares.get('piano', '—')} | {r['bleed']['overall_pct']} | "
                f"{r['reconstruction_snr_db']} |"
            )
    lines += ["", "## Summary", "", "```json",
              json.dumps(report["summary"], ensure_ascii=False, indent=2), "```"]
    (folder / "stems_6s_eval.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    songs = _bench().list_songs(args.source)
    report = evaluate(songs, args.work, split=split_with)
    write_report(report, args.report)
    print(json.dumps(report["summary"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
