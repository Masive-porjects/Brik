# 01b — Route ownership port (Block 1 blocker, backend half)

Reference: `odd/tasks/master-remediation.md`, T1 (Block 1 blocker), S1 S3 S10.
User decision 2026-11-19: "Portar a develop (Recommended)". Applied as uncommitted changes on `develop`; `deploy/u1` untouched (read with `git show` only).

## Verdict

**DONE (backend), uncommitted.** Every `{session_id}` and `{job_id}` route on `develop`, plus `POST /api/agent/chat` (session id in the body) and `POST /api/jobs/master` (track in the body), now goes through the existing ownership rule in `api/ownership.py` (`require_owner`) before any file access, decode, DSP, job creation or mutation. No schema, migration, key or new table. One public-contract change for non-owners, documented below.

Guarantee (S3): "Metadata desconocida nunca concede acceso ni habilita eliminación." Unreadable job owners and track rows deny. No auto-claim of legacy sessions.

## Mechanism (develop's model kept)

`api/ownership.py` (extends the helper from 45f376d, same `require_owner` rule, D2):

| Helper | Use |
|---|---|
| `require_owner(owner_id, ctx, detail)` | unchanged: exact owner; unowned only for anonymous `ctx=None`; else 404 |
| `get_owned_session(session_id, ctx, detail="Session not found", store=None)` | lookup + `require_owner`; missing and foreign give the same 404 |
| `require_session_owner` | FastAPI dependency wrapping `get_owned_session`; declared as an endpoint parameter **after** `require_license`, so the license gate still answers 403 first |
| `JobOwnerGuard(detail)` | dependency for `{job_id}` routes: owner = `meta.user_id`; missing, foreign and unreadable owner (non-string, empty, non-mapping meta) all give the route's own "X job '…' not found" 404 |
| `owner_meta(ctx)` | `{"user_id": ctx.user_id}` or `{}` for job meta |

`mix._get_owned_session` now delegates to `get_owned_session`. Jobs bind the owner in the same `store.create` call (`meta.user_id`, the field project/separate jobs already use).

## Route matrix

All rows covered by `tests/test_route_ownership_matrix.py` (5 callers: A-on-A allowed, B-on-A 404, anon-on-A 404, anon-on-legacy allowed, A-on-legacy 404; denied cases also assert no session mutation and no job created) and by `tests/test_route_guards_static.py`.

| Route | Guard | Was guarded before? |
|---|---|---|
| GET `/session/{id}` | inline `require_owner` (upload.py, unchanged) | yes |
| POST `/session/{id}/process`, `/prerender`, `/reference/{preset}`, `/reset`, `/reference-file`, `/compare-reference` | `require_session_owner` | no |
| GET `/session/{id}/prerender/status`, `/prerender/{preset}`, `/audio/reference/{preset}`, `/audio/reference-file`, `/audio/{type}`, `/metrics`, `/raw`, `/raw-mastered`, `/download/{fmt}` | `require_session_owner` | no |
| POST `/session/{id}/split`; GET `/stems`, `/stems-manifest`, `/stem/{name}` | `require_session_owner` | no |
| GET `/session/{id}/music-info` | `require_session_owner` | no |
| POST `/session/{id}/mix` | `require_session_owner` | no |
| GET `/session/{id}/audio/mix` | inline `require_owner` ("Mix not found for this session") | yes |
| POST `/session/{id}/mix/preview`; GET `/mix/preview/audio`, `/mix/preview/original` | `_get_owned_session` → `get_owned_session` | yes |
| POST `/session/{id}/beat/generate`; GET `/beat/{beat}/audio` | songstarter `_require_session_owner` (dev fallback, unchanged) | yes |
| POST `/agent/chat` | `get_owned_session(..., "Sesión '…' no encontrada.", store=load_sessions())` | no |
| POST `/jobs/mix/{id}`, `/jobs/agent/{id}`, `/jobs/agent/{id}/analyze` | `require_session_owner` + owner bound in meta | no |
| GET `/jobs/master/{job}`, `/jobs/mix/{job}`, `/jobs/separate/{job}`, `/jobs/agent/{job}`, `/jobs/agent/{job}/events` | `JobOwnerGuard` | no |
| POST `/jobs/master` | `_authorize_master_payload` (below) | no |

Extra tests: `tests/test_job_access.py` (owner binding at submit, anonymous submits record no owner, foreign submit creates no job), `tests/test_master_job_ownership.py` (master scoping).

## Master jobs (0f2294a, adapted)

`_authorize_master_payload` runs before any job is created or executed:

- Body `user_id` is replaced by the verified identity (`None` when anonymous). Never trusted.
- `input_storage_path` must be `{caller_id}/…`; `..`, `.`, empty segments or a single segment give 404. An anonymous caller owns no prefix.
- `input_storage_path` containing `:`, `%` or `\` gives 404, because `download_storage_file` strips everything before the first `:` and the storage server may decode `%` or treat `\` as a separator. The path that is checked has to be the path that is read. *(Added after the independent verification, finding F1.)*
- `input_audio_url` must be `http://` or `https://`, otherwise 404. The worker uses `input_audio_url or input_storage_path` and reads any non-http source as a path in the originals bucket, so a non-http URL used to skip the prefix check. *(F1.)*
- Track owner: `tracks.select("user_id").eq("id", track_id)` with the server client. This is the same table/column `dsp_worker.execute_master_job` already reads; no new table or column. The owner goes through `require_owner`: owned track only for its owner; a track with no row only for an anonymous caller (whose job has `user_id=None`, so the worker persists nothing to any account).
- Lookup error or unreadable row: 503 (fail closed) or 404. Never allow.
- No server client: anonymous caller or the dev identity (`token=None`) may proceed (the worker can't read or persist either); a real token whose owner can't be checked gets 503.

## Deviations from deploy/u1 and why

| deploy/u1 | Here | Why |
|---|---|---|
| `owner_user_id` field, `session_access.py`, `docs/sql/r1_sessions_owner_user_id.sql` | not ported | Keep develop's `owner_id` + `require_owner`. Schema change not authorized (S10). |
| `auth_for_mode` requires identity on every private route; legacy sessions denied to everyone; `session_auth_mode` log/enforce | not ported | D2 (user-approved): anonymous callers keep anonymous/legacy sessions; authenticated callers get 404 on them. |
| `dependencies=[Depends(require_session_access)]` on the decorator | dependency as an endpoint parameter after `require_license` | Decorator dependencies run before the license gate and would turn the existing 403 into 401 (`test_licensed_route_rejects_invalid_token_after_license_gate`). |
| Missing job falls through to the handler's 404 in log mode; uniform "Job not found" | `JobOwnerGuard` reuses each route's existing detail | No change of response text for the owner; missing and foreign stay indistinguishable. |
| Master: 401 for anonymous; dev bypass via `settings.dev_identity` | anonymous goes through `require_owner` (404 on owned tracks/paths); dev bypass = `ctx.token is None` | `dev_identity`/`environment` gating does not exist on develop; D2 keeps anonymous behaviour for unowned resources. |
| `rag_search` and `master_stateless` require identity | not changed | No session or job id involved; out of this blocker's scope. |
| upload.py / batch.py / songstarter.py edits | not touched | Already guarded on develop; outside the allowed edit surfaces. |

## Public contract changes (S1 #12)

For the legitimate owner and for anonymous callers on anonymous sessions: no change of status code or response shape. Changes only for non-owners:

- Foreign or anonymous access to an owned session/job: was 200, now 404 with the existing not-found detail.
- Authenticated access to a legacy unowned session/job: was 200, now 404.
- `POST /jobs/master`: body `user_id` is ignored; a foreign track or storage path is 404 "Track not found"; an unverifiable owner is 503. A non-http `input_audio_url`, or an `input_storage_path` containing `:`, `%` or `\`, is 404 (Studio only declares these fields in a type and sends no such values).
- **Applies to the owner too:** routes that used to ignore `Authorization` now validate it. An expired or invalid bearer gets 401. When Supabase auth is unavailable and `allow_dev_auth` is off, the answer is 503. Studio's bearer port refreshes once on 401, then signs the user out. *(Verifier advisory A2.)*

**Studio compatibility:** owned sessions and jobs now need `Authorization: Bearer` on every call, including polls, media and downloads. On develop Studio does not send it on most of these calls today. The parallel Studio port (e30d2bd, 226136b) adds it. Signed-in users break until both halves land together. `<audio src>` can't send headers, so media has to be fetched as an authorized blob (the Studio half covers this).

## Tests changed because they encoded insecure behaviour

- `tests/test_project_jobs.py`: `TestProjectPoll` mix and master polls now send the owner's `_auth()`. Before, they polled user-a's job anonymously.
- `tests/test_separate_jobs.py`: `TestSeparatePoll` two polls now send `_auth()`, for the same reason.

No other existing test was changed.

## Stopped for S10

- No piece needed a schema change or a new table. `sessions.owner_user_id` SQL from deploy/u1 is deliberately not ported.
- **Residual (not stopped, documented):** `dsp_worker.execute_master_job` still copies `tracks.user_id` into `payload.user_id` when no source is given. This is safe now because the route checked the owner first, but direct non-HTTP callers of the worker are not scoped. That's outside the allowed edit surface.
- Anonymous sessions are still reachable by anyone who holds the id (D2 by design). Closing that needs a product decision (deploy/u1's "identity required" mode).

## Validation

| Check | Result |
|---|---|
| RED (before the implementation) | `test_route_guards_static.py`: 2 failed (25 session routes and 5 job routes unguarded). `test_route_ownership_matrix.py`: 127 failed / 85 passed. |
| GREEN focused (matrix, static, job access, master ownership, session ownership, ownership, project jobs, separate jobs) | 304 passed |
| Full audiomind suite | **2358 passed**, 0 failed |
| Ruff `check --no-cache .` | 4 errors, the baseline set (demo_guard N818, test_splitter_event_loop I001×2 + F401) |
| mypy strict, win32 and `--platform linux` | 38 errors each; the same set as before (diffed with line numbers ignored) |

`test_job_access.py` and `test_master_job_ownership.py` were written after the implementation. Their RED was not observed separately; the matrix covers the same routes.

Independent verification: pending. This changes security guards and a public contract (Risk items 2 and 3), so the parent should run an independent verifier.
