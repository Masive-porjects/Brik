# "Discard masters": what `POST /api/projects/{id}/dsp/reset` does

Same as `POST /api/session/{id}/reset` (`reset_session_master`, `apps/audiomind/src/audiomind/api/mastering.py`).
The studio button is **Descartar masters / Discard masters** and asks for confirmation first
(`apps/studio/src/features/mastering/components/DiscardMastersButton.tsx`).

| Discarded (session state) | Kept |
|---|---|
| Any render in progress for the session (cancelled, cannot publish) | The original file and its analysis |
| The master: `mastered_path`, `master_r2_key`, `master_result`, `mastering_report`, `validation` | The stems (`stem_r2_keys`) |
| Every preset master (`preset_masters`); their R2 keys go to the superseded ledger | The mix files (`mix_path`, `mix_r2_key`, `mix_analysis`) |
| The loaded reference (`reference_*`) | The project document, project states and library assets |
| `mix_status` → `none`: the mix stops feeding the master until the user mixes again | Every R2 object and local WAV (nothing is deleted) |

Status goes back to `uploaded`. In the studio, the knobs go back to their defaults, the active preset is cleared and so
is the client's preset cache. If the request fails, nothing changes on screen and the error is shown.

Tests: `apps/audiomind/tests/test_reset_session.py` (`TestResetNeverDeletesSources`),
`apps/studio/src/features/mastering/hooks/useMasteringWorkflow.project.test.ts` (IA6),
`apps/studio/src/features/mastering/components/DiscardMastersButton.test.tsx`.
