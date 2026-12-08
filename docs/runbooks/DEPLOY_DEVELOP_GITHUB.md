# Deploy develop from GitHub (one button)

Workflow: `.github/workflows/deploy-develop.yml` (Bloque 6B, Paso 4). It deploys the orchestrator Worker and the DSP
container image to **develop only** (`wrangler deploy --env develop`). There is no production path in it, and a guard
step fails the run if `deploy:develop` ever stops targeting `--env develop`.

## How to run it

GitHub only shows the **Run workflow** button for a `workflow_dispatch` workflow whose file exists on the default
branch (`main`). Until this file reaches `main`, the button does not appear; `gh workflow run deploy-develop.yml
--ref integration/r1-22` may be refused as "workflow not found" for the same reason (not verified here). Merging the
workflow file to `main` is the reliable path, and it is safe: the workflow only ever deploys develop.

GitHub → **Actions** → **deploy-develop** → **Run workflow** → pick the branch (for now `integration/r1-22`) → **Run**.
The last step calls `https://waveai-orchestrator-develop.waveiamusic.workers.dev/health` and fails if it does not
answer `{"status":"ok"}`.

## Secrets the owner creates

Create them in the repository that runs the workflow (Settings → Secrets and variables → Actions). Best: inside a
GitHub environment named `develop` (Settings → Environments → `develop`), so only this job can read them; the workflow
already declares `environment: develop`.

| Secret | Value |
|---|---|
| `CLOUDFLARE_ACCOUNT_ID` | The Cloudflare account id (dashboard → Workers & Pages → right column "Account ID"). |
| `CLOUDFLARE_API_TOKEN` | A new API token, created only for this workflow (below). |

### Cloudflare API token, minimum permissions

Dashboard → My Profile → API Tokens → **Create Custom Token**:

- **Account resources:** Include → only the WaveIA account.
- **Permissions (Account):**
  - `Workers Scripts` → **Edit** (uploads the Worker and its Durable Object binding).
  - `Containers` → **Edit** (pushes the image to Cloudflare's registry and updates the container application).
- No Zone permissions, no R2, no D1, no user-level permissions.
- Optional: restrict client IP is not possible with GitHub-hosted runners; set an expiry date instead and rotate it.

These two scopes are inferred from what `wrangler deploy --env develop` does (upload the script, push the image,
modify the container application); Cloudflare's docs do not publish an exact list for Containers. If the first run
fails with an authorization error, the log names the API call: add only the permission that call needs, and record it
here.

The Worker's own runtime secrets (Supabase, R2 credentials, license key, ...) stay in Cloudflare (`wrangler secret put
--env develop`, see `B4_CLOUDFLARE_SECRETS.md`). The workflow never reads or overwrites them.

## Notes

- One deploy at a time (`concurrency: deploy-develop`); a second click waits for the first.
- The image build needs Docker and disk: the job frees runner disk first. A full build with PyTorch and the baked
  Demucs models takes a while; the job timeout is 90 minutes.
- Production is still deployed by hand from a trusted machine (`npm run deploy:prod`, guarded by
  `scripts/deploy-guard.mjs`), only with the owner's go.
