# 01c — Studio auth port (Block 1 blocker, Studio half)

Spec: `odd/tasks/master-remediation.md`, T1, S1 S3. User decision 2026-11-19: "Portar a develop (Recommended)". Uncommitted working-tree changes only; `deploy/u1` was read with `git show` and never checked out or modified.

## Verdict

**DONE (Studio half), validated with mocks only.** Every Studio call to a session- or job-scoped backend route now sends `Authorization: Bearer <Supabase access token>` when the user is signed in, and sends no Authorization header when the user is anonymous. Protected media (`<audio>`, WaveSurfer, `<a download>`, global player, decoded buffers) loads through an object URL fetched with the bearer when the user is signed in. Anonymous users keep the bare URL, exactly as before. Backend contracts and URLs are unchanged.

## Mechanism (one header builder)

- `authHeaders()` (`apps/studio/src/adapters/api/client.ts`, which predates this port; `b4b9c9c` and earlier) stays the only builder: license headers plus the bearer when there is a session. It never throws.
- New `authorizedFetch(input, init)` and the existing `apiRequest` share one private body, `fetchWithAuthHeaders`. It merges `authHeaders()`, and on a 401 for a request that carried a bearer it refreshes once, retries, and then runs `handleUnauthorized` and throws `ApiError(401)`. Non-OK responses such as a 404 for a foreign or missing session are returned to the caller. `apiRequest` keeps its historic behaviour unchanged (`refreshAnonymous = true`, throws on non-OK).
- New `adapters/api/authMedia.ts`: `fetchAuthorizedObjectUrl` (authorizedFetch → blob → object URL), `resolveMediaUrl` (no token → bare URL, no fetch; token → object URL), `revokeObjectUrl` (only `blob:`).
- New `adapters/api/useAuthorizedMediaUrl.ts`: `needsAuthorizedFetch` (parsed origin + path match against `API_BASE`, so a hostile host that merely starts with the same string does not match), and the `useAuthorizedMediaUrl(url)` hook. The hook revokes the object URL when the URL changes and on unmount. It ignores and revokes stale responses, never re-exposes a revoked URL when the URL switches A → B → A, and passes non-backend URLs through unchanged.

## Calls and media covered

| File | Call / media | Mechanism | Test |
|---|---|---|---|
| `adapters/api/client.ts` | `processAudio`, `resetSession`, `renderReference`, `splitStems`, `listStems`, `downloadStem`, `fetchStemsManifest`, `mixTracks`, `submitMixJob`, `getMixJobState`, `submitAgentAnalyzeJob`, `submitAgentJob`, `getAgentJobStatus`, `streamAgentJobEvents` (SSE), `chatWithBrik`, `downloadMastered`, `submitMasterJob`, `getMasterJobStatus` | `authorizedFetch` | `client.test.ts` "session/job routes — Supabase bearer (ownership)": bearer when signed in, no header and no redirect when anonymous (18 + 18 cases), license header kept, 401 → refresh → retry, 404 → error without redirect |
| `adapters/api/client.ts` | `getSession` / `getProcessingProgress` | unchanged: `strictAuthFetch` for `authenticated`, license-only for explicit `anonymous-demo` (existing uncommitted work) | existing tests |
| `adapters/api/client.ts` | beats, `createSession`, `fetch*BeatAudioBlob` | unchanged: already `fetch` + `authHeaders()` | existing "SongStarter auth headers" |
| `adapters/api/album.ts` | album + mix preview | unchanged: `strictAuthFetch` (`b4b9c9c`) | existing `album.test.ts` |
| `adapters/audio/AudioProcessor.ts` | decoded original/mastered buffers | `authorizedFetch` for backend URLs, plain `fetch` otherwise | via `needsAuthorizedFetch` tests |
| `app/mezclas/page.tsx`, `features/mastering/components/MobileMasteringView.tsx` | Player original/mastered | `useAuthorizedMediaUrl` | hook tests |
| `features/mastering/components/AnalysisSidebar.tsx`, `MasteringCanvas.tsx` | StereoField mastered | `useAuthorizedMediaUrl` | hook tests |
| `features/mastering/components/AgentPanel.tsx` | A/B before/master | `useAuthorizedMediaUrl` | hook tests |
| `features/mastering/components/AgentStemStack.tsx` | stem lanes (WaveSurfer), global player mix/master | `useAuthorizedMediaUrl`; `resolveMediaUrl` + revoke of the previous object URL | hook + authMedia tests |
| `presentation/components/MixPanel.tsx` | A/B original + mix player, mix download link | `useAuthorizedMediaUrl` | hook tests |
| `presentation/components/StemSplitter.tsx` | stem player + download link | `useAuthorizedMediaUrl` | hook tests |
| `presentation/components/Player.tsx` | Crudo reference audio | `useAuthorizedMediaUrl` | hook tests |

## Deviations from deploy/u1 and why

1. **No rename to `apiHeaders`.** develop's `authHeaders` is the shared builder and is already imported by beats, album and tests. The port reuses it under its current name, so there is still one header builder.
2. **An anonymous 401 does not trigger refresh or login.** On deploy/u1, every 401 signs the user out and redirects. Here `authorizedFetch` returns the response for a request without a bearer, so guest sessions behave as before. `apiRequest` keeps its old path.
3. **Anonymous media keeps the bare URL.** deploy/u1 always fetched a blob. Here `resolveMediaUrl` skips the fetch when there is no token, which keeps streaming and range requests for guests ("same URL behavior as today").
4. **`uploadAudio` is untouched.** It already sends the bearer through `getAccessTokenWithFallback`. deploy/u1 replaced that with the shared builder and dropped the raw localStorage fallback and its console logs. That is a separate behaviour change and is out of this scope.
5. **No `SessionNotFoundError` or `sessionNotFound` workflow state.** `useMasteringWorkflow.ts` has uncommitted work in progress. A 404 still surfaces through each caller's existing error path, and session restore already drops the stored id on failure.
6. **The hook state is keyed by URL.** It does not call setState synchronously inside the effect, because develop's ESLint config `react-hooks/set-state-in-effect` rejects that. It also fixes a re-exposure of a revoked URL on A → B → A, which deploy/u1 does not handle.

## Verification (baseline = same commands before any edit)

| Command | Baseline | After |
|---|---|---|
| `vitest run` (apps/studio) | 3 failed / 242 passed, 24 files | 3 failed / 297 passed, 26 files. Same 3 failures, pre-existing in `logTrackEvent.test.ts` |
| `tsc --noEmit -p .` | 2 errors (`client.test.ts` TS18048, pre-existing) | the same 2 errors, shifted 11 lines by the new imports |
| `eslint src` | 0 errors, 46 warnings | 0 errors, 46 warnings |
| `next build` | not run: the `build` script needs bun plus a workspace build, and may need the network | not run |

RED observed before implementing: 20 bearer tests failed (18 signed-in calls, license + bearer, 401 refresh/retry), and `authMedia`/`useAuthorizedMediaUrl` failed to import. All are GREEN after.

## Residual risks

- Validated only with mocked `fetch` and Supabase. No end-to-end run against the backend's new `require_owner` routes.
- Beat endpoints use `fetch` + `authHeaders()` without the 401 refresh/retry path. They carry the same header, but an expired token there fails instead of refreshing.
- `uploadAudio` keeps its own token lookup (same header shape, different source, logs token length).
- Explicit `anonymous-demo` session reads send no bearer by design. If a signed-in user ever hits that path for an owned session, they get a 404.
- Signed-in media is downloaded whole before playback (no streaming). Large files cost memory, and the global player's last object URL is kept until it is replaced.
- `checkLicense` and `activateLicense` remain unauthenticated (not session-scoped).
