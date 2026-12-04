"""Bloque 3B B3 (ND2): project asset keys carry role, preset and source.

The key is server-only, so it is where a chosen master records which preset
and which source (original or mix) it is a master of. One strict parser reads
them back; anything it does not recognise is ``None``, never a guess.
"""

from __future__ import annotations

import pytest

from audiomind.services import object_keys
from audiomind.services.object_keys import AssetKeyInfo, parse_asset_key

OWNER = "user-a"
PROJECT = "11111111-1111-4111-8111-111111111111"
ASSET = "22222222-2222-4222-8222-222222222222"


def _scope() -> str:
    return object_keys.owner_scope(OWNER)


def _project(*parts: str) -> str:
    return "/".join((_scope(), "projects", PROJECT, *parts))


def test_master_key_layout_and_round_trip() -> None:
    key = object_keys.project_master_key(OWNER, PROJECT, "mix", "fuego", ASSET)

    assert key == _project("master", "mix", "fuego", f"{ASSET}.wav")
    assert object_keys.belongs_to_owner(key, OWNER)
    assert parse_asset_key(key) == AssetKeyInfo(role="master", preset_id="fuego", source="mix")


def test_mix_key_layout_and_round_trip() -> None:
    key = object_keys.project_mix_key(OWNER, PROJECT, ASSET)

    assert key == _project("mix", f"{ASSET}.wav")
    assert parse_asset_key(key) == AssetKeyInfo(role="mix")


def test_reference_cache_key_round_trip() -> None:
    key = object_keys.project_reference_key(OWNER, PROJECT, "universal", ASSET)

    assert key == _project("cache", "reference", "universal", f"{ASSET}.wav")
    assert parse_asset_key(key) == AssetKeyInfo(role="reference", preset_id="universal")


@pytest.mark.parametrize(
    ("parts", "expected"),
    [
        (("original", f"{ASSET}.wav"), AssetKeyInfo(role="original")),
        (("original", f"{ASSET}.mp3"), AssetKeyInfo(role="original")),
        (("stem", f"{ASSET}.wav"), AssetKeyInfo(role="stem")),
        (("master", f"{ASSET}.wav"), AssetKeyInfo(role="master")),
        (("masters", "mixjob_0123456789ab.wav"), AssetKeyInfo(role="master")),
        (("stems", "sep_0123456789ab", "vocals.wav"), AssetKeyInfo(role="stem")),
    ],
)
def test_existing_layouts_are_recognised(parts: tuple[str, ...], expected: AssetKeyInfo) -> None:
    assert parse_asset_key(_project(*parts)) == expected


@pytest.mark.parametrize(
    "key_parts",
    [
        ("master", "both", "fuego", f"{ASSET}.wav"),  # unknown source
        ("master", "original", "../x", f"{ASSET}.wav"),  # path trick
        ("master", "original", "Fuego", f"{ASSET}.wav"),  # charset
        ("master", "original", "fuego", "not-a-uuid.wav"),
        ("master", "original", "fuego", f"{ASSET}.mp3"),
        ("mix", f"{ASSET}.mp3"),
        ("mix", "x", f"{ASSET}.wav"),
        ("original", "..", f"{ASSET}.wav"),
        ("stems", "sep_0123456789ab", "piano.wav"),
        ("unknown", f"{ASSET}.wav"),
        ("cache", "reference", "universal"),
        (),
    ],
)
def test_unrecognised_layouts_are_none(key_parts: tuple[str, ...]) -> None:
    assert parse_asset_key(_project(*key_parts)) is None


@pytest.mark.parametrize(
    "key",
    [
        None,
        "",
        f"projects/{PROJECT}/original/{ASSET}.wav",  # unscoped legacy layout
        f"demo/projects/{PROJECT}/original/{ASSET}.wav",
        f"{'a' * 32}/projects/not-a-project/original/{ASSET}.wav",
        f"{'a' * 32}/beats/{ASSET}/beat.wav",
        f"{'a' * 32}/{ASSET}/{ASSET}/master/out.wav",  # a session artifact
        f"{'a' * 32}/projects/{PROJECT}//original/{ASSET}.wav",
    ],
)
def test_foreign_shapes_are_none(key: str | None) -> None:
    assert parse_asset_key(key) is None


@pytest.mark.parametrize(
    ("source", "preset_id", "asset_id"),
    [
        ("both", "fuego", ASSET),
        ("original", "../fuego", ASSET),
        ("original", "", ASSET),
        ("original", "a" * 65, ASSET),
        ("original", "fuego", "../x"),
    ],
)
def test_master_key_refuses_bad_segments(source: str, preset_id: str, asset_id: str) -> None:
    with pytest.raises(ValueError):
        object_keys.project_master_key(OWNER, PROJECT, source, preset_id, asset_id)


def test_mix_key_refuses_a_bad_asset_id() -> None:
    with pytest.raises(ValueError):
        object_keys.project_mix_key(OWNER, PROJECT, "../x")
