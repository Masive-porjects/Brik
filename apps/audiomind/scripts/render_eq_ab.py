"""Blind A/B of the Match EQ reference (Bloque 5C, B).

Renders each song twice with the same analysis and preset: once with today's
flat-referenced Match EQ ("current") and once against released music
("corrected", ``released_baseline=True``). The two masters are brought to the
SAME integrated loudness (the louder one is turned down, so no peak can rise),
written as FLAC, and named A/B at random. The key (which side is which) goes
to a separate local file that is never uploaded.

    python scripts/render_eq_ab.py --out <dir> --key <file> SONG [SONG ...]
    python scripts/render_eq_ab.py --out <dir> --upload eq-5c

``--upload BATCH`` sends ``<dir>/pairs`` to ``ab/BATCH/`` in the bucket the
environment names (``AUDIOMIND_R2_BUCKET``); the storage layer refuses the
production bucket outside production (decision D9). The flag in the
deployment is not touched.
"""

from __future__ import annotations

import argparse
import json
import secrets
from pathlib import Path

import numpy as np
import soundfile as sf

#: Loudness both sides of a pair end up at must agree within this (LU).
MATCH_TOLERANCE_LU = 0.1
PRESET = "universal"


def _match(a: np.ndarray, b: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray, float, float]:
    from audiomind.processing.loudness import measure_lufs

    la, lb = measure_lufs(a.T, sr), measure_lufs(b.T, sr)
    target = min(la, lb)
    a = a * 10 ** ((target - la) / 20)
    b = b * 10 ** ((target - lb) / 20)
    return a, b, measure_lufs(a.T, sr), measure_lufs(b.T, sr)


def render(songs: list[Path], out: Path, key_path: Path) -> None:
    from audiomind.analysis.analyzer import analyze_audio
    from audiomind.api.mastering import _build_preset_params
    from audiomind.processing.engine import process_audio

    work, pairs_dir = out / "work", out / "pairs"
    work.mkdir(parents=True, exist_ok=True)
    pairs_dir.mkdir(parents=True, exist_ok=True)
    rng = secrets.SystemRandom()
    manifest_path = pairs_dir / "manifest.json"
    # Saved after EVERY pair, so an interrupted run resumes and never loses
    # the key of a pair it already wrote.
    key = json.loads(key_path.read_text(encoding="utf-8")) if key_path.exists() else {}
    manifest = (
        json.loads(manifest_path.read_text(encoding="utf-8"))["pairs"]
        if manifest_path.exists()
        else []
    )
    done = {item["pair"] for item in manifest}
    for index, song in enumerate(songs, 1):
        pair = f"{index:02d}"
        if pair in done and pair in key:
            assert key[pair]["song"] == song.name, (pair, song.name, key[pair]["song"])
            print(f"{pair} {song.name}: already rendered")
            continue
        analysis = analyze_audio(song)
        params = _build_preset_params(PRESET)
        sides = {}
        for name, released in (("current", False), ("corrected", True)):
            path = work / f"{pair}_{name}.wav"
            result = process_audio(song, path, params, analysis, released_baseline=released)
            assert result["match_eq_baseline"] == ("released" if released else "flat")
            sides[name] = path
        cur, sr = sf.read(sides["current"], always_2d=True)
        cor, sr2 = sf.read(sides["corrected"], always_2d=True)
        assert sr == sr2
        cur, cor, l_cur, l_cor = _match(cur, cor, sr)
        assert abs(l_cur - l_cor) <= MATCH_TOLERANCE_LU, (song, l_cur, l_cor)
        flip = rng.random() < 0.5
        a, b = (cor, cur) if flip else (cur, cor)
        for side, audio in (("A", a), ("B", b)):
            sf.write(pairs_dir / f"{pair}_{side}.flac", audio, sr, subtype="PCM_24")
        key[pair] = {"song": song.name, "A": "corrected" if flip else "current",
                     "B": "current" if flip else "corrected"}
        manifest.append({"pair": pair, "title": song.stem, "lufs": round(l_cur, 2),
                         "genre": analysis.detected_genre})
        key_path.parent.mkdir(parents=True, exist_ok=True)
        key_path.write_text(json.dumps(key, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest_path.write_text(
            json.dumps({"preset": PRESET, "pairs": manifest}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"{pair} {song.name}: both at {l_cur:.2f} LUFS", flush=True)
    print(f"key -> {key_path} (keep it apart; never upload it)")


def upload(out: Path, batch: str) -> None:
    from audiomind.services import storage

    pairs_dir = out / "pairs"
    for path in sorted(pairs_dir.iterdir()):
        content_type = "audio/flac" if path.suffix == ".flac" else "application/json"
        storage.upload_file(str(path), f"ab/{batch}/{path.name}", content_type=content_type)
        print("uploaded", f"ab/{batch}/{path.name}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--key", type=Path)
    parser.add_argument("--upload", metavar="BATCH")
    parser.add_argument("songs", nargs="*", type=Path)
    args = parser.parse_args()
    if args.key is not None and args.key.resolve().is_relative_to(args.out.resolve()):
        # Everything under --out/pairs is uploaded: the key must live apart.
        parser.error("--key must be outside --out, so it can never be uploaded")
    if args.songs:
        if args.key is None:
            parser.error("--key is required when rendering")
        render(args.songs, args.out, args.key)
    if args.upload:
        upload(args.out, args.upload)


if __name__ == "__main__":
    main()
