# P0-1 — SongStarter security (auth, session ownership, path containment)

Branch: `develop` · Delivery: single work-unit commit (no push/merge) · Backend runner: `pytest` · Studio runner: `bun run test`

## Specs

- **S1** — The seven SongStarter routes are private. Missing credentials in production → `401`.
- **S2** — Invalid Bearer token → `401`.
- **S3** — `generate_beat`, `get_beat_audio` and `save_beat` verify that `session_id` belongs to `ctx.user_id`; a foreign session → `404`. UUID is never used as authorization.
- **S4** — Saved beats carry `owner_id` in `beat.json`. `list_beats` filters by owner; `get_beat`, `get_saved_beat_audio` and `delete_beat` return `404` for foreign beats.
- **S5** — Strict identifiers (`beat_id` `^[A-Za-z0-9_-]{1,64}$`, `session_id` UUID, `stem` allowlist), `resolve()` + `is_relative_to()` containment, symlinks rejected/skipped.
- **S6** — `DEV_USER_ID` is never valid auth in production. `allow_dev_auth` defaults to `False`; an unvalidatable token fails closed.
- **S7** — Legitimate flows still work. Audio playback uses authenticated fetch + blob URLs, with revocation on beat change/unmount.
- **S8** — Tests prove S1–S7 without weakening existing assertions.

## Tasks

- **T1** — Fail-closed auth: `settings.allow_dev_auth`, `get_optional_user_context`, conftest harness pin.
- **T2** — Session ownership: `SessionData.owner_id`, set on `/upload` and `/session/new`.
- **T3** — SongStarter hardening: auth, session ownership, beat ownership, ID/stem validation, containment, symlink rejection.
- **T4** — Backend tests: `test_songstarter_security.py` + auth headers in `test_songstarter_api.py`.
- **T5** — Studio: auth headers on the 5 beat calls, authenticated blob audio, real session creation.
- **T6** — Studio tests: auth headers + blob URL cache concurrency/revocation.
- **T7** — Verification: pytest, lint, build, test.

## Log

- **L1** — User approved P0-1 with two adjustments: (1) include session ownership in P0-1, applied to `generate_beat`, `get_beat_audio` and `save_beat`, verifying the beat belongs to the session and returning 404 for foreign resources; (2) clarify test isolation and make `DEV_USER_ID` never valid auth in production, without weakening tests. Also: verify real stem names, review blob URL concurrency/revocation, and investigate legacy beats before proposing a migration.
- **L2** — Inspection: sessions are `SessionData` in an in-memory dict + `sessions.payload` jsonb; no owner column. `uploadAudio` already sends Bearer. `/session/new` is only used by tests. `SongStarter` falls back to a client-generated `ss-...` id that is never registered. `projects/` is empty and production storage is ephemeral (no R2/volume), so there are no durable legacy beats to migrate. Real stems are `kick, snare, hihat_closed, hihat_open, clap, bass, chords`.
