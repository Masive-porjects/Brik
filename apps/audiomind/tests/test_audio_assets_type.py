"""Every audio_assets insert also writes the legacy ``type`` column (Bloque 3A U2).

The develop database keeps a NOT NULL ``audio_assets.type`` from an older
schema. The backend's vocabulary is ``kind``; writing ``type = kind`` on every
insert keeps the project flow working there without a migration.
"""

from __future__ import annotations

from typing import Any

from audiomind.services import project_jobs, separate_jobs


class _CaptureClient:
    def __init__(self) -> None:
        self.inserted: list[dict[str, Any]] = []

    def table(self, _name: str) -> _CaptureClient:
        return self

    def insert(self, row: dict[str, Any]) -> _CaptureClient:
        self.inserted.append(dict(row))
        return self

    def execute(self) -> Any:
        class _Resp:
            data = [dict(self.inserted[-1], id="asset-1")]

        return _Resp()


def test_master_asset_rows_carry_type_equal_to_kind() -> None:
    capture = _CaptureClient()
    project_jobs._register_master_asset(
        client=capture,
        project_id="p1",
        user_id="u1",
        r2_key="projects/p1/master/a.wav",
        sample_rate=44100,
        duration_seconds=1.0,
        channels=2,
        asset_format="wav",
        size_bytes=10,
    )
    assert capture.inserted[0]["type"] == capture.inserted[0]["kind"] == "master"


def test_stem_asset_rows_carry_type_equal_to_kind() -> None:
    capture = _CaptureClient()
    separate_jobs._register_stem(
        client=capture,
        project_id="p1",
        user_id="u1",
        stem_name="drums",
        r2_key="projects/p1/stem/a.wav",
        sample_rate=44100,
        duration_seconds=1.0,
        size_bytes=10,
        media_hash=None,
    )
    assert capture.inserted[0]["type"] == capture.inserted[0]["kind"] == "stem"
