# waveai-orchestrator — Cloudflare Containers orchestrator (phase 1 spike)

A minimal Cloudflare Worker that fronts the existing AudioMind FastAPI DSP
image (`apps/audiomind/Dockerfile`) on Cloudflare Containers. It is the
orchestration cornerstone of the Cloudflare migration: the browser keeps
uploading/downloading audio straight against R2 as the phases land, while
this Worker owns routing into the 4 vCPU / 12 GiB DSP containers.

## Quick path

1. Prerequisites: a Cloudflare account with the Workers **Paid** plan
   (Containers are not available on Free) and `r2` + `containers` enabled.
2. `npx wrangler login` inside this folder.
3. Install once in this folder so the workspace root `bun install` of the
   main repo does not pull Wrangler for CI:
   `npm install --prefix . --no-save` or a plain `bun install` here.
4. Deploy a preview: `npx wrangler deploy` → use the printed
   `*.workers.dev` URL.
5. Smoke: `curl <preview>/__diag` (orchestrator alive) and
   `curl <preview>/health` (proxied into the container). For the full DSP
   smoke, upload the 6 s fixture with `POST /api/upload` then run
   `POST /api/session/{id}/process` against the same preview URL;
   expect `completed` with `progress=1.0`.

## DEVELOP-only environment

The `develop` Wrangler environment deploys `waveai-orchestrator-develop`, with
its own container app and SQLite-backed Durable Object namespace. The root
configuration still deploys `waveai-orchestrator`; never use a bare deploy for
DEVELOP.

The Python `AUDIOMIND_ENVIRONMENT` stays `production` here. The Wrangler
environment name is `develop`, but the runtime security mode must keep API docs
hidden and authentication fail-closed.

### Local validation

```bash
cd apps/orchestrator
npx tsc --noEmit
npx wrangler deploy --dry-run
npx wrangler deploy --dry-run --env develop
```

### One-time DEVELOP secrets

Run from `apps/orchestrator`. Each command prompts for the value; do not put
values in shell history, source files, or chat. Use the DEVELOP Supabase URL
`https://cugltenppujxjuesrqim.supabase.co` for `AUDIOMIND_SUPABASE_URL`. Use the
service-role key that belongs only to that project. The publishable/anon key
below is public, but it is set through the same prompted path so no value is
committed to tracked configuration.

```bash
npx wrangler secret put AUDIOMIND_SUPABASE_URL --env develop --name waveai-orchestrator-develop
npx wrangler secret put AUDIOMIND_SUPABASE_SERVICE_ROLE_KEY --env develop --name waveai-orchestrator-develop
npx wrangler secret put AUDIOMIND_SUPABASE_ANON_KEY --env develop --name waveai-orchestrator-develop
npx wrangler secret put AUDIOMIND_R2_ENDPOINT --env develop --name waveai-orchestrator-develop
npx wrangler secret put AUDIOMIND_R2_ACCESS_KEY_ID --env develop --name waveai-orchestrator-develop
npx wrangler secret put AUDIOMIND_R2_SECRET_ACCESS_KEY --env develop --name waveai-orchestrator-develop
```

Optional, only when the DEVELOP container needs the LLM panel:

```bash
npx wrangler secret put GEMINI_API_KEY --env develop --name waveai-orchestrator-develop
```

`AUDIOMIND_R2_BUCKET=brikmaster-develop` is a non-secret var in `wrangler.jsonc`;
do not also set it as a secret. `AUDIOMIND_SESSION_STORE_BACKEND=supabase` is a
non-secret var and is explicitly forwarded to the Python container.

### Deploy and recycle

```bash
cd apps/orchestrator
npx wrangler deploy --env develop
```

After changing Worker secrets or vars, stop the DEVELOP `dsp-smoke` container
instance or wait for the configured 10-minute idle recycle. The Python process
reads forwarded environment values only at container start.

## What deploys

| Component | File | Role |
|-----------|------|------|
| `DSPContainer` | `src/container.ts` | Keyed container instance of the AudioMind image, port 8000, sleep 10m |
| Worker router | `src/index.ts` | `/__diag` liveness; `/api/*` proxy to the keyed instance |
| Wrangler config | `wrangler.jsonc` | Builds `../audiomind/Dockerfile` into the managed registry, `standard-4` |

## Phase plan

| Phase | Scope | Gate |
|-------|-------|------|
| 1 (this spike) | Worker + container `/health` and `/process` smoke | preview URL responds |
| 2 | Browser → R2 presigned upload/download (endpoint already exists in the backend) | 100 MB file never crosses the Worker |
| 3 | Cloudflare Queues: producer + consumer, one job per keyed container | DLQ on poison job |
| 4 | Studio on Workers via OpenNext | independent of the backend |
| 5 | DNS/cutover; Railway kept warm as rollback | p95 + cost validated |

## Notes and known caveats

- The spike routes everything to the single `dsp-smoke` key; phase 3 will
  key one instance per job id.
- The container stores sessions in memory per instance; pin
  `AUDIOMIND_SESSION_STORE_BACKEND=supabase` before any multi-instance
  routing, otherwise state does not survive between `env.DSP.get()` keys.
- Wrangler builds the image from `../audiomind/Dockerfile`; the
  `ENV PORT=8000` pin there keeps the container aligned with
  `defaultPort = 8000` (Cloudflare does not inject `$PORT` like Railway —
  Railway still overrides it at runtime, so main-side deploys are unaffected).
- If `wrangler deploy` rejects the DO migration, switch
  `new_sqlite_classes` to `new_classes` in `wrangler.jsonc`.
