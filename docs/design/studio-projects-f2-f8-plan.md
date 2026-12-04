# Studio → Projects, phases F2–F8: implementation plan (Bloque 3B)

Source: owner's brief `docs/briefs/Bloque-3B.md` (decisions 1–8 and the phase acceptance criteria) and the design `docs/design/studio-projects.md`. This file is the plan writers read by reference. Read-only exploration produced it on 2026-12-04, against the production schema backup `supabase-backup-2026-12-04_0958`.

## Schema facts (production backup)

- `audio_assets`: no jsonb, no `preset_id`/`source`/`deleted_at`; `kind` CHECK = `original|stem|master`; legacy `type` NOT NULL, no CHECK.
- `projects`: no `deleted_at`, no metadata column.
- `project_states.state` jsonb, written only by the frontend `mixStateStore` (invariant I1, `api/projects.py:35-41`). Do not use it for server state.
- `project_documents.document_json.master_intent` already carries `preset_id`, `parameters`, `master_name`.
- `dsp_jobs.meta` and `sessions.payload` are jsonb.

## Decisions not covered by the brief (defaults adopted, documented, reversible)

| ID | Question | Default adopted |
|---|---|---|
| ND1 | How the client stops naming `session_id` | Explicit routes under `/api/projects/{pid}/…` guarded by a new `owned_project_session` dependency (the route inventory test only sees `APIRoute`s). Guest demo keeps its anonymous `session_id`, isolated in a demo adapter (D3). |
| ND2 | Where preset/source/role live | In the server-only key: `{scope}/projects/{pid}/master/{source}/{preset_id}/{aid}.wav`, `{scope}/projects/{pid}/mix/{aid}.wav`; mixes keep `kind='master'` (as `project_jobs.py:439`), role parsed from the key by one strict `parse_asset_key`. Real columns → backlog (additive migration). |
| ND3 | Soft delete storage | Additive migration `projects.deleted_at timestamptz` + partial index, applied by the owner before deploy. Only the service role writes it; a trigger blocking `authenticated` from changing it goes to `supabase/pending-migrations/`. Code tolerates the column being absent (list filters in Python, DELETE answers 503). |
| ND4 | Mixes durable? | Each delivered mix becomes a durable asset (server-side copy): the E2E criterion requires mixes to survive, and a session reset clears `mix_r2_key`. |
| ND5 | "Mis beats" storage | R2 manifest `{scope}/beats/{beat_id}/{beat.wav,beat.json}` listed with `storage.list_keys`; delete = tombstone in the manifest (physical delete OFF); retention always treats `{scope}/beats/` as referenced. Alternative (`user_beats` table) → backlog. |
| ND6 | Reference ("Crudo") player, MP3 | Reference render uploaded on demand to an R2 cache key, then signed. MP3 download stays an authorized stream (download, not a player). |
| ND7 | Legacy tracks | Listen and download only; no edit, no delete (delete removes files from the frozen buckets). Tracks with `storage_path` `r2:` already have a project and are hidden from the legacy list. |
| ND8 | Job resume | `GET /projects/{pid}/jobs` reads `dsp_jobs.meta.project_id`; `project_states` untouched (I1). |
| ND9 | URL | `/mezclas?project=<id>&asset=<id>` (`asset` picks the track inside an album). |

## Units

Backend: B1 → (B2, B3, B6 parallel) → B5 (after B3: both edit `projects.py`), B4 (after T10/T11), B7 (after album Bearer) → T1. Studio: S1 ∥ S2 → S3 → S4 ∥ S5 ∥ S6 → S7 → F8.

### B1 – Project session core and restart robustness (backend, ~220 lines)
`api/project_sessions.py`: split `open_project_session` (`:168-209`) into `resolve_project_session(client, ctx, pid, asset_id=None) -> SessionData`; add the `owned_project_session` dependency; optional body `{asset_id}` (albums; today the newest original wins, `project_jobs.py:377-421`); a reused session still `ANALYZING` with no analysis task running is rescheduled (gap: after a restart it stays `ANALYZING` forever, `project_sessions.py:92-102`). `POST /projects/{pid}/session` returns `{project_id, asset_id, status, reused}`; never `session_id` (remove from `ProjectSessionOut` `:58-65`) or keys. Tests in `tests/test_project_sessions.py`: `test_response_names_no_session_id`, `test_asset_id_selects_that_original`, `test_foreign_asset_id_is_404`, `test_reused_analyzing_session_after_restart_is_rescheduled`; update tests reading `session_id`.

### B2 – Project DSP routes (backend, ~380 lines)
New `api/project_dsp.py` + one line in `main.py` + `tests/test_route_ownership_inventory.py` (new mechanism `owned_project_session`). Under `/api/projects/{pid}` (Bearer): `GET /dsp` (state), `POST /dsp/process?preset_id&source` (body `MasteringParameters`, wraps `process_session`), `POST /dsp/reset` (`reset_session_master`), `POST /dsp/reference/{preset_id}` (`render_reference`), `GET /dsp/download/{fmt}?preset_id` (existing download handler, streamed). Call existing handlers; do not edit `mastering.py`. Response `ProjectDspState` = `SessionData` dump without `session_id`, keys, `*_path`, `output_path`, plus `has_original`, `has_master`, `has_mix`. Tests `tests/test_project_dsp.py`: `test_routes_resolve_callers_project_session`, `test_other_users_project_is_404_on_every_route`, `test_state_has_no_session_id_paths_or_keys` (recursive JSON walk), `test_soft_deleted_project_is_404` (after B5).

### B3 – Signed media and chosen master (backend, ~380 lines)
`services/storage.py` `copy_object(src, dst)` (guarded by `refuse_production_writes`); `services/object_keys.py` `project_master_key`, `project_mix_key`, `parse_asset_key`; new `api/project_media.py`; `api/projects.py` `AssetOut` (`:205-219`) gains `role`, `preset_id`, `source` (`r2_key` stays until S7). `GET /projects/{pid}/media?kind=original|master|mix|reference&preset_id&source&asset_id` → `{url, expires_in}` (key from asset or project session; `belongs_to_owner` before signing; 409 `not_ready` while a preset key is missing). `POST /projects/{pid}/masters {preset_id, source}` → `AssetOut`: copy the preset render to `project_master_key`, one row per (preset, source) upserted via the service role (only writer of `r2_key`), deterministic `asset_id`. Tests: `tests/test_project_media.py` (`test_signs_only_owner_scoped_keys`, `test_preset_not_uploaded_is_409`, `test_reference_uploaded_once_then_signed`, `test_url_host_is_r2_not_api`), `tests/test_project_masters.py` (`test_choose_creates_asset`, `test_rechoose_same_preset_updates_same_row`, `test_other_preset_new_row`, `test_copy_refused_on_prod_bucket_in_dev`, `test_stale_fenced_render_not_registered`).

### B4 – Mixes as assets and project jobs (backend, ~350 lines)
After the fenced publication in `services/mix_jobs.py:375` and `api/mix.py:214` (agent mix after T11): new `services/project_assets.py` `register_session_mix(session, key, job_id)` copies the mix into the project layout (idempotent, `uuid5(job_id)`). New `api/project_jobs_api.py`: `POST /projects/{pid}/jobs/session-mix`, `/jobs/agent`, `/jobs/agent/analyze` wrapping `api/jobs.py` and stamping `meta.project_id`; `GET /projects/{pid}/jobs?active=1` → `{job_id, kind, status}`; `POST /agent/chat` accepts `project_id` instead of `session_id` (`api/agent.py:600`); job polling stays on `/api/jobs/*/{job_id}` without `session_id` in responses. Tests: `test_delivered_mix_registers_one_asset`, `test_fenced_stale_mix_registers_nothing`, `test_jobs_list_only_this_project`, `test_chat_by_project_rejects_foreign`, `test_job_status_has_no_session_id`.

### B5 – Soft delete and retention grace (backend + migration, ~300 lines)
`api/projects.py`: `_get_owned_project` (`:353-376`) → 404 when `deleted_at` set; `list_projects` (`:453-467`) filters it; new `DELETE /projects/{pid}` (ownership proven with the user's token, then the service role writes `deleted_at = now()`, 204). `services/retention.py:280-287` and `retention_report.py:463`: assets of a project deleted < 30 days ago stay referenced (`grace_until` in the report); after that unreferenced; deletion stays OFF (D7); `{scope}/beats/` always referenced (ND5). Migration ND3 + pending trigger + runbook entry. Tests: `test_deleted_project_hidden_from_list_get_assets_session_media`, `test_delete_other_users_project_404`, `test_delete_without_column_is_503_and_list_still_works`, `test_retention_keeps_deleted_project_assets_within_30_days`, `test_retention_never_deletes_with_flag_off`.

### B6 – "Mis beats" (backend, ~350 lines)
`api/songstarter.py`: `save_beat` (`:315-378`) uploads WAV + `beat.json` (with `media_hash`) to the R2 manifest instead of local `projects_dir`; `list_beats` (`:382-417`) lists the R2 prefix; `GET /beat/{id}/audio` → signed URL; `DELETE` writes a tombstone. `POST /projects/{pid}/assets/from-beat {beat_id}` copies the beat as a new `kind='original'` asset with `media_hash` (so F1 accepts it). Tests: `test_beat_survives_restart`, `test_list_only_own_scope`, `test_attach_creates_original_and_session_opens`, `test_deleted_beat_hidden_object_kept`.

### B7 – Album as one project (backend, ~250 lines)
`api/batch.py`: `POST /projects/{pid}/album/negotiate|process {asset_ids[]}`, each id via `resolve_project_session(asset_id)`. Tests: `test_album_by_asset_ids_owner_only`, `test_foreign_asset_in_list_is_404`, `test_no_session_ids_in_response`.

### T1 – E2E: user returns after a Container restart (backend pytest, ~300 lines)
New `tests/test_return_after_restart.py` (fakes from `test_projects_api.py`, in-memory R2 recording signed keys, session backend fake from `test_session_backend.py`). Flow: create project, presign, PUT, PATCH, open session, analysis; process preset X on the original; choose master X/original; complete a mix job (mix asset). Restart: `upload_mod.sessions.clear()` + `sessions.update(load_sessions())`, reset `session_fencing` and the job store, `rmtree(settings.upload_dir)`, clear `project_sessions._open_locks`; time +5 days. Assert: project listed; assets = original, mix, master `preset_id=X source=original`; no `r2_key`/`session_id` anywhere; `/media` signs the expected key per asset; `POST /session` 200 `reused` with original rehydrated; `GET /dsp` shows X completed; user B 404 everywhere; after B5 a deleted project disappears. Playwright: only a guest spec (`e2e/tests/guest_save_requires_account.spec.ts`); an authenticated return flow would need a login on the shared production Supabase.

### S1 – Project adapter and upload by project (F2, Studio, ~350 lines)
New `src/adapters/api/projects.ts` (`openProject`, `getProjectDsp`, `processProject`, `resetProject`, `chooseMaster`, `getMediaUrl`, `listProjectJobs`, `deleteProject`). `useMasteringWorkflow` `handleFileSelected` (`:332-519`), signed-in branch: create project → presign → PUT → PATCH → `POST /session` → poll `GET /dsp`; drops `uploadAudio` (`:399`), `createTrackRecord` (`:358`), `logTrackEvent`. Guest keeps `POST /upload`. Navigate to `?project=`. i18n: `upload.guestSaveRequiresAccount` ("Modo demo: nada se guarda. Crea una cuenta para guardar tus proyectos."), `upload.guestCreateAccountCta`, `errors.projectOpenFailed`. Vitest `projects.test.ts`.

### S2 – Signed-URL players with automatic re-sign (Studio, ~300 lines)
New `src/adapters/api/useSignedMediaUrl.ts` `{projectId, kind, presetId, source, assetId}` → `{src, onError}`: re-sign on `<audio>` error / 403, proactively at `expires_in − 60 s`, keep position, max 2 retries, never send the Bearer to the R2 host. Replaces `useAuthorizedMediaUrl` in `Player.tsx`, `MixWaveformAB.tsx`, `GlobalAudioPlayer.tsx`, `audioPlayerStore.ts`, `StemSplitter.tsx`, `AgentStemStack.tsx` when a project is present; guest keeps blobs. i18n `player.mediaExpiredRetrying`, `player.mediaUnavailable`.

### S3 – Mastering workflow on the project (Studio, ~400 lines, split S3a/S3b if larger)
UMW process/preset (`:565-733`) → `processProject`; reset (`:736-760`) → `resetProject`; delete `persistMasterToCloud` (`:529-562`); download/consolidate (`:791-936`) → `chooseMaster` + signed URL (WAV) or authorized stream (MP3); `handleLoadTrackProject` (`:941-1117`) → `openProject(pid, assetId)`. `useAutosaveDraft` → `project_documents.master_intent` (`PUT /document` with `expected_version`). `app/mezclas/page.tsx` → `?project`/`asset`, `SessionData` → `ProjectDspState`.

### S4 – Library by projects, legacy read-only, soft delete (Studio, ~350 lines)
`LibraryView.tsx` lists `GET /projects` + read-only "Anteriores" (legacy tracks, `storage_path NOT LIKE 'r2:%'`); remove `deleteTrack` use; "Eliminar proyecto" → `deleteProject` (confirm copy: hidden immediately, audio kept 30 days).

### S5 – Mix, agent and stems by project (Studio, ~400 lines)
`MixPanel.tsx` → `jobs/session-mix` + `useSignedMediaUrl(kind=mix)`; `AgentPanel.tsx` → project job/chat routes; `agentStudioStore.ts:119` resume via `listProjectJobs`; `StemSplitter.tsx` → `POST /projects/{pid}/separate` + asset media.

### S6 – "Mis beats" (Studio, ~250 lines)
`SongStarter.tsx`: "Mis beats" tab, signed playback, "Adjuntar a proyecto"; guest sees sign-in to save.

### S7 – Album as project + F4 contract cleanup
`AlbumMastering.tsx` → one project, one original asset per track, B7 routes. Remove `r2_key` from `PresignOut`/`AssetOut`/`AssetDownloadOut`, `parseR2Key`/`toR2StoragePath`; test `test_project_contract_has_no_keys_or_session_ids`.

### F8 – Cleanup
Remove session pointers in localStorage/IndexedDB for signed-in users, the `tracks`/`masters` writers in `trackStorageService`, session-id client functions (moved to `adapters/api/demo.ts`); guard vitest `noSessionIdOutsideDemo.test.ts`.

## Risks
Concurrent edits (`client.ts`, `mastering.py`, `models/audio.py`) → new modules/adapters. Key-encoded metadata needs one strict parser. Server-side copies are per chosen master/mix, not per click. Soft-delete migration must be applied before deploying this branch. This branch's backend must not ship with main's Studio (S2a; F4 widens it). One Container only (D8).
