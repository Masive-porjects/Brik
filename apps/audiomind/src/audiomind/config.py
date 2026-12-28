import re
from pathlib import Path
from typing import Literal, TypedDict

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings

# Path to the backend/ directory (parent of src/)
_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent


#: Vercel project and team whose preview deployments may call the API from a
#: browser. Exactly two preview shapes are accepted (Starlette uses fullmatch):
#:   deployment   https://<project>-<9 lower-case alphanumerics>-<team>.vercel.app
#:   branch alias https://<project>-git-<branch>-<team>.vercel.app
#: The deployment hash has no hyphen, so a foreign team whose slug merely ends
#: in ours cannot pass that shape. Residual risk (low, accepted): the branch
#: alias segment allows hyphens, so a foreign team whose slug ends in
#: "-<our team>" and has a project named like ours could match the alias shape,
#: and a foreign project could be named after one of our deployment hostnames.
#: The API authenticates with bearer tokens, not cookies, so a matching origin
#: still cannot act as a user without stealing that user's token.
# The production R2 bucket. Only a backend whose AUDIOMIND_ENVIRONMENT is
# "production" may write to it (services/storage.py); every other environment
# fails closed, so a developer .env can never write into production again.
PRODUCTION_R2_BUCKET = "brikmaster-outputs"

VERCEL_PROJECT_NAME = "wave-ia-studio"
VERCEL_TEAM_SLUG = "waveiamusic-3974"


def vercel_preview_origin_regex(project: str, team: str) -> str:
    """Origins of ``project``'s previews in ``team`` (matched with fullmatch)."""
    p, t = re.escape(project), re.escape(team)
    return rf"https://{p}-(?:[a-z0-9]{{9}}|git-[a-z0-9]+(?:-[a-z0-9]+)*)-{t}\.vercel\.app"


class DocsUrls(TypedDict):
    openapi_url: str | None
    docs_url: str | None
    redoc_url: str | None


def docs_urls(environment: str) -> DocsUrls:
    """FastAPI docs routes: the interactive docs and schema are not public in production."""
    if environment == "production":
        return {"openapi_url": None, "docs_url": None, "redoc_url": None}
    return {"openapi_url": "/openapi.json", "docs_url": "/docs", "redoc_url": "/redoc"}


class Settings(BaseSettings):
    app_name: str = "AudioMind"
    debug: bool = True

    # File storage
    upload_dir: Path = _BACKEND_DIR / "uploads"
    output_dir: Path = _BACKEND_DIR / "outputs"
    samples_dir: Path = _BACKEND_DIR / "samples"
    projects_dir: Path = _BACKEND_DIR / "projects"
    # Pre-built mastered tracks (hackathon / demo speedup)
    prebuilt_dir: Path = _BACKEND_DIR / "prebuilt"
    max_file_size_mb: int = 200

    # Processing
    target_lufs: float = -14.0
    sample_rate: int = 44100

    # Server
    host: str = "0.0.0.0"
    port: int = 8000
    # CORS: local dev origins + the production Studio (Vercel). A deployment
    # that doesn't override these must still allow the production origins, or
    # the browser sees a CORS-silent 502 and the frontend "freezes" mid-master.
    cors_origins: list[str] = [
        "https://www.brikmusic.online",
        "https://brikmusic.online",
        "https://wave-ia-studio.vercel.app",
        "http://localhost:3000",
        "http://localhost:5173",
    ]
    # CORS regex: only the previews of OUR Vercel project in OUR team (see
    # VERCEL_PROJECT_NAME / VERCEL_TEAM_SLUG). Any other *.vercel.app site can
    # be deployed by anyone and is refused. Starlette matches with fullmatch.
    # Set AUDIOMIND_CORS_ORIGIN_REGEX="" to keep the exact allowlist only.
    cors_origin_regex: str = vercel_preview_origin_regex(
        VERCEL_PROJECT_NAME, VERCEL_TEAM_SLUG
    )

    # License
    license_key: str = ""  # AUDIOMIND_LICENSE_KEY env var

    # Auth fail-closed switch. The fixed DEV identity is reachable only when
    # this is explicitly true AND Supabase is unavailable. Production must
    # leave it false: a token that cannot be validated is then a 503, never a
    # user. Local development without Supabase may set it explicitly.
    allow_dev_auth: bool = False  # AUDIOMIND_ALLOW_DEV_AUTH

    # ── Client demo mode ────────────────────────────────────────────────
    # All demo knobs default to the historic "master all presets" behavior
    # so a deployment that sets no env vars is byte-for-byte the same as
    # before this feature. The demo deployment (Vercel/Railway) overrides:
    #   AUDIOMIND_PRERENDER_MODE=on_demand          (no automatic preset DSP)
    #   AUDIOMIND_MAX_CONCURRENT_DSP=1              (serialize heavy DSP)
    #   AUDIOMIND_DEMO_MAX_DURATION_SECONDS=240     (demo upload cap: 4 min)
    #   AUDIOMIND_MAX_FILE_SIZE_MB=200              (room for a 10-min PCM24
    #                                                44.1k stereo ≈ 127 MB; the
    #                                                demo keeps its 240 s cap)
    #   AUDIOMIND_SESSION_TTL_MINUTES=60            (janitor prunes idle uploads)
    prerender_mode: Literal["all", "on_demand"] = "all"
    max_concurrent_dsp: int = 2
    demo_max_duration_seconds: float = 0.0
    session_ttl_minutes: int = 0

    # ── Supabase Cloud Integration (Fase 6) ─────────────────────────────
    supabase_url: str = Field(
        default="",
        validation_alias=AliasChoices(
            "AUDIOMIND_SUPABASE_URL",
            "SUPABASE_URL",
            "NEXT_PUBLIC_SUPABASE_URL",
        ),
    )
    supabase_service_role_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "AUDIOMIND_SUPABASE_SERVICE_ROLE_KEY",
            "SUPABASE_SERVICE_ROLE_KEY",
            "SUPABASE_SERVICE_KEY",
        ),
    )
    supabase_anon_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "AUDIOMIND_SUPABASE_ANON_KEY",
            "SUPABASE_ANON_KEY",
            "NEXT_PUBLIC_SUPABASE_ANON_KEY",
        ),
    )
    supabase_originals_bucket: str = Field(
        default="audio-originals",
        validation_alias=AliasChoices(
            "AUDIOMIND_SUPABASE_ORIGINALS_BUCKET",
            "SUPABASE_ORIGINALS_BUCKET",
        ),
    )
    supabase_masters_bucket: str = Field(
        default="audio-masters",
        validation_alias=AliasChoices(
            "AUDIOMIND_SUPABASE_MASTERS_BUCKET",
            "SUPABASE_MASTERS_BUCKET",
        ),
    )
    # Which store owns the session record: "auto" (Supabase when it is
    # configured AND its table probes clean, the file mirror otherwise),
    # "supabase" (force, no fallback) or "file" (never touch the network).
    #
    # "auto" is what production wants. "file" exists for the test suite: it
    # pins the backend at import time, BEFORE `api.upload` builds its in-memory
    # dict, so a developer's real credentials can never make the suite read or
    # write the production `sessions` table. That is the same class of leak as
    # the one the conftest storage fixture already prevents for R2.
    session_store_backend: str = Field(
        default="auto",
        validation_alias=AliasChoices(
            "AUDIOMIND_SESSION_STORE_BACKEND",
            "SESSION_STORE_BACKEND",
        ),
    )

    # ── Cloudflare R2 (S3-compatible object storage) ─────────────────────
    # Credentials are ENV-ONLY on purpose: there is deliberately NO default
    # value here. A credential baked into source is a leaked credential the
    # moment the file is read, logged, or committed, and it silently keeps
    # working in environments that were never configured. An unconfigured
    # deployment must fail loudly (see ``r2_is_configured``) instead of
    # quietly shipping uploads to an anonymous bucket.
    #
    # Both naming conventions are accepted so an operator can use either the
    # Cloudflare-flavoured ``CLOUDFLARE_R2_*`` or the project-wide
    # ``AUDIOMIND_R2_*`` prefix. ``AliasChoices`` resolves in list order: the
    # FIRST alias present wins, so ``AUDIOMIND_R2_*`` takes precedence and the
    # others are ignored. Never keep two sets with different values: the
    # backend would read the prefixed one while the dashboard makes the other
    # look authoritative, and a rotated secret in the losing name is invisible.
    r2_endpoint: str = Field(
        default="",
        validation_alias=AliasChoices(
            "AUDIOMIND_R2_ENDPOINT", "CLOUDFLARE_R2_ENDPOINT", "R2_ENDPOINT"
        ),
    )
    r2_access_key_id: str = Field(
        default="",
        validation_alias=AliasChoices(
            "AUDIOMIND_R2_ACCESS_KEY_ID",
            "CLOUDFLARE_R2_ACCESS_KEY_ID",
            "R2_ACCESS_KEY_ID",
        ),
    )
    r2_secret_access_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "AUDIOMIND_R2_SECRET_ACCESS_KEY",
            "CLOUDFLARE_R2_SECRET_ACCESS_KEY",
            "R2_SECRET_ACCESS_KEY",
        ),
    )
    r2_bucket: str = Field(
        default="",
        validation_alias=AliasChoices(
            "AUDIOMIND_R2_BUCKET",
            "CLOUDFLARE_R2_BUCKET",
            "R2_BUCKET_NAME",
        ),
    )
    # Deployment environment (AUDIOMIND_ENVIRONMENT). Only "production" may
    # write to PRODUCTION_R2_BUCKET; the production Worker sets it in
    # wrangler.jsonc, env.develop sets "develop", local defaults here.
    environment: str = "development"
    # Server secret for the opaque owner scope of R2 keys (Bloque 2 U2): the
    # first key segment is HMAC-SHA256(owner_id) under this secret, so keys
    # never carry a user id in clear. ENV-ONLY, at least 32 characters. When R2
    # is configured (a real deployment) and this is missing or short, building
    # a key fails closed (StorageError) instead of falling back to the clear
    # owner id. Rotating it only changes the scope of NEW keys: readers use the
    # key stored on the session/job, so existing objects stay readable.
    object_key_secret: str = ""

    # Retention (R1.20, Bloque 2 U4) runs in REPORT-ONLY mode. This flag is
    # OFF in every environment (AUDIOMIND_RETENTION_DELETE_ENABLED) and, even
    # when flipped, real deletion is not implemented: the code path refuses
    # until the owner decides the deletion policy.
    retention_delete_enabled: bool = False

    # INERT since R1.22k: no response is built from it. Session audio is only
    # served through presigned URLs (15 min at most) or authenticated API
    # routes, never through a permanent public bucket URL. Kept so existing
    # environments that still set it keep validating; do not reintroduce a
    # reader.
    r2_public_url: str = Field(
        default="",
        validation_alias=AliasChoices(
            "AUDIOMIND_R2_PUBLIC_URL",
            "CLOUDFLARE_R2_PUBLIC_URL",
            # Bare name, matching the alias set already accepted for
            # endpoint/keys/bucket. Without it an operator who names the other
            # five R2_* vars naturally is left with this one silently empty,
            # and every read falls back to a presigned URL.
            "R2_PUBLIC_URL",
        ),
    )

    # ── Durable job store ────────────────────────────────────────────────
    # A BackgroundTask dies with the worker process: if the container
    # restarts mid-job the task is gone and nothing ever marks it failed. A
    # lease (in seconds) lets the status endpoint recognise such an orphan and
    # report it as ``error`` instead of leaving the client polling a job that
    # will never finish.
    job_lease_seconds: int = 900

    # ── Stem separation (Demucs ONNX) ────────────────────────────────────
    # The ONNX graph dominates the container's peak RSS: htdemucs fp32 is
    # ~302 MiB of weights, fp16weights ~158 MiB. On a small Railway container
    # the fp32 graph is what pushes inference into the OOM killer ("Killed"
    # with no Python traceback, surfaced to the client as a 502 while the job
    # record already says "completed").
    #
    # KEEP IN SYNC with the precision baked into apps/audiomind/Dockerfile
    # (the prewarm step). These two drift apart silently: demucs-onnx keys its
    # cache by precision, so asking for fp32 when only fp16weights was baked
    # just downloads fp32 on the first separation, which is exactly the
    # request-time download this setting exists to remove.
    #
    # Overridable with AUDIOMIND_DEMUCS_PRECISION, but changing it away from
    # fp16weights requires re-baking the image.
    demucs_precision: Literal["fp32", "fp16weights"] = "fp16weights"

    # Run Demucs in a child process so its memory is reclaimed on exit.
    #
    # HTDemucs reserves memory that ONNX Runtime and numpy never return to the
    # OS. Measured on Railway (dev, 8 GB): the mastering chain peaks at ~170 MB,
    # but after a single mix the container could not serve the next master — the
    # kernel SIGKILLed it. Isolating the separation removes the cause instead of
    # buying more RAM.
    #
    # Set AUDIOMIND_DEMUCS_ISOLATED=false for in-process runs (local
    # debugging, or tests that stub the model).
    demucs_isolated: bool = True

    # Generous: a 30s probe took 227s on 8 vCPU without a GPU. Long tracks on a
    # busy container need room, and a timeout mid-separation is worse than slow.
    demucs_timeout_seconds: int = 1800

    # Thread cap for the isolated child. ONNX Runtime and OpenBLAS each spawn one
    # thread per core by default and their per-thread arenas stack up; on an
    # 8-vCPU box the child was SIGKILLed at startup (exit -9, no traceback).
    # 4 keeps every core busy without the multiplicative arenas. 0 = let the
    # libraries decide.
    demucs_threads: int = 4

    # ── Transporte del LLM del bucle agéntico ────────────────────────────
    # CON CUIDADO: `extra="forbid"` está activo (default de BaseSettings). Una
    # clave escrita en el `.env` que ningún campo declare NO se ignora — revienta
    # el arranque con `ValidationError: Extra inputs are not permitted`, en
    # tiempo de import. Es a propósito (un typo falla fuerte en vez de leerse
    # como default silencioso), y por eso TODA perilla nueva va acá abajo.
    #
    # Cada campo acepta las dos formas del nombre: la pelada (LLM_PROVIDER), que
    # es la que escribe el operador, y la prefijada (AUDIOMIND_LLM_PROVIDER), que
    # es la convención del resto del backend.
    llm_provider: str = Field(
        default="gemini",
        validation_alias=AliasChoices("LLM_PROVIDER", "AUDIOMIND_LLM_PROVIDER"),
    )
    # Modelo concreto. Vacío = el default del adaptador (Gemini usa su cadena de
    # retiro). Cambiar SOLO el modelo es una línea de este archivo.
    agent_model_name: str = Field(
        default="",
        validation_alias=AliasChoices(
            "AGENT_MODEL_NAME",
            "AUDIOMIND_AGENT_MODEL_NAME",
        ),
    )
    # Credencial de los proveedores que no son Gemini.
    llm_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("LLM_API_KEY", "AUDIOMIND_LLM_API_KEY"),
    )
    # Host del proveedor. Vacío = el default del adaptador.
    llm_base_url: str = Field(
        default="",
        validation_alias=AliasChoices("LLM_BASE_URL", "AUDIOMIND_LLM_BASE_URL"),
    )
    # La key de Gemini, declarada para que el `.env` por fin funcione: el
    # transporte leía `os.environ` a secas, y pydantic-settings NO copia el
    # env_file al entorno del proceso, así que una key escrita en el archivo
    # nunca llegaba al cliente.
    gemini_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("GEMINI_API_KEY", "AUDIOMIND_GEMINI_API_KEY"),
    )

    # ── Brik IA (Bloque 5) ──────────────────────────────────────────────
    # BRIK_AI_RECOMMEND: "Brik IA recomienda, tú apruebas" (the proposal
    # endpoints and the studio card). On in develop, off unless set.
    brik_ai_recommend: bool = Field(
        default=False,
        validation_alias=AliasChoices("BRIK_AI_RECOMMEND", "AUDIOMIND_BRIK_AI_RECOMMEND"),
    )
    # BRIK_AI_LLM: let the LLM reword the proposal and write the analysis
    # diagnosis, and show the chat. Off by default: every number comes from
    # the deterministic rules either way.
    brik_ai_llm: bool = Field(
        default=False,
        validation_alias=AliasChoices("BRIK_AI_LLM", "AUDIOMIND_BRIK_AI_LLM"),
    )
    # MATCH_EQ_RELEASED_BASELINE (Bloque 5C B): the master's Match EQ reads the
    # song against typical released music instead of flat, which stops the
    # systematic treble boost. OFF until the owner's blind A/B decides.
    match_eq_released_baseline: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "MATCH_EQ_RELEASED_BASELINE", "AUDIOMIND_MATCH_EQ_RELEASED_BASELINE"
        ),
    )
    # MASTER_ADAPTIVE_LIFT (Bloque 6 Q3): the loudness stage may lift a track
    # past +6 dB (up to +12) when its recurring peaks tolerate it with at most
    # 3 dB of limiting, and says so. OFF until the owner's blind test decides.
    master_adaptive_lift: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "MASTER_ADAPTIVE_LIFT", "AUDIOMIND_MASTER_ADAPTIVE_LIFT"
        ),
    )
    # ENGINEER_MIX (Bloque 6 Q2): the stem mix decides per stem from what it
    # measures (balance, subtractive EQ, de-esser, sidechain, masking, width,
    # parallel blend when the separation bleeds) and records each decision
    # with its reason, and gain-stages the bus to the source's loudness (the
    # bench measured the plain bus at -21 LUFS for a -14 target, F3). ON by
    # default since master-quality-pass S2; production sets it off explicitly
    # until the owner's blind test.
    engineer_mix: bool = Field(
        default=True,
        validation_alias=AliasChoices("ENGINEER_MIX", "AUDIOMIND_ENGINEER_MIX"),
    )
    # DELIVERY_QC (Bloque 6 Q4): the master is checked before delivery
    # (clipping, true peak, spectral change, dynamics loss, artifacts); a
    # failure is corrected or said. ON by default since master-quality-pass
    # S2; production sets it off explicitly until the owner's blind test.
    delivery_qc: bool = Field(
        default=True,
        validation_alias=AliasChoices("DELIVERY_QC", "AUDIOMIND_DELIVERY_QC"),
    )
    # MASTER_GENRE_TARGETS (Bloque 6 Q3): the proposal's loudness target
    # follows the genre and the destination (streaming, club, CD), and urban
    # genres may ask for a louder master (-8/-9 LUFS) when the transients
    # survive it. OFF until the owner decides.
    master_genre_targets: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "MASTER_GENRE_TARGETS", "AUDIOMIND_MASTER_GENRE_TARGETS"
        ),
    )
    # DEMUCS_6S (Bloque 6 Q1): separate with htdemucs_6s (adds guitar and
    # piano). The four canonical stems stay what the mix reads (``other`` =
    # guitar + piano + the rest); the instruments are kept apart for the
    # stems panel. Measured on the bench (7 songs, 4 threads): ~1.06x the time
    # of htdemucs and the same peak memory (4.9-5.7 GB). OFF until the
    # owner's blind test decides.
    demucs_6s: bool = Field(
        default=False,
        validation_alias=AliasChoices("DEMUCS_6S", "AUDIOMIND_DEMUCS_6S"),
    )
    # MASTER_STEREO_GUARD (master-quality-pass S1): the Clarity side reverb
    # may raise the side by at most 1 dB, and the master's stereo correlation
    # may not fall more than 0.15 below the input's (the bench measured
    # 0.86 -> 0.17 on 11/13 songs). ON by default; off restores the previous
    # render exactly.
    master_stereo_guard: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "MASTER_STEREO_GUARD", "AUDIOMIND_MASTER_STEREO_GUARD"
        ),
    )
    # PREVIEW_30S (preview-30s S1/S2): ``GET /session/{id}/preview/{type}``
    # serves an exact 30 s slice of a master rendered on the whole track.
    # OFF by default: the route answers 404 and the studio keeps its flow.
    preview_30s: bool = Field(
        default=False,
        validation_alias=AliasChoices("PREVIEW_30S", "AUDIOMIND_PREVIEW_30S"),
    )

    model_config = {
        "env_prefix": "AUDIOMIND_",
        "env_file": str(_BACKEND_DIR / ".env"),
        "env_file_encoding": "utf-8",
    }

    @property
    def r2_is_configured(self) -> bool:
        """True only when every credential needed to reach the bucket is set."""
        return all(
            (
                self.r2_endpoint,
                self.r2_access_key_id,
                self.r2_secret_access_key,
                self.r2_bucket,
            )
        )


settings = Settings()

# Ensure directories exist
settings.upload_dir.mkdir(parents=True, exist_ok=True)
settings.output_dir.mkdir(parents=True, exist_ok=True)
settings.samples_dir.mkdir(parents=True, exist_ok=True)
settings.projects_dir.mkdir(parents=True, exist_ok=True)
settings.prebuilt_dir.mkdir(parents=True, exist_ok=True)
