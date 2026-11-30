import tempfile
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings

# Path to the backend/ directory (parent of src/)
_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent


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
    max_file_size_mb: int = 50

    # Per-execution scratch only. The default is outside the checkout and is
    # created lazily by the scratch manager; uploads/, outputs/ and projects/
    # remain unchanged until the durable-originals phase.
    scratch_dir: Path = Field(
        default=Path(tempfile.gettempdir()) / "brikmaster-audiomind" / "scratch",
        validation_alias=AliasChoices("AUDIOMIND_SCRATCH_DIR"),
    )
    scratch_quota_bytes: int = Field(
        default=4 * 1024**3,
        ge=1,
        validation_alias=AliasChoices("AUDIOMIND_SCRATCH_QUOTA_BYTES"),
    )
    scratch_job_reservation_bytes: int = Field(
        default=512 * 1024**2,
        ge=1,
        validation_alias=AliasChoices("AUDIOMIND_SCRATCH_JOB_RESERVATION_BYTES"),
    )
    scratch_min_free_bytes: int = Field(
        default=512 * 1024**2,
        ge=0,
        validation_alias=AliasChoices("AUDIOMIND_SCRATCH_MIN_FREE_BYTES"),
    )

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
        "http://localhost:3000",
        "http://localhost:5173",
    ]
    # CORS regex net: any *.vercel.app origin reaches the public demo without
    # re-adding each Vercel project hash on every redeploy (the demo project
    # keeps changing its .vercel.app hash). The demo service is public anyway
    # (no license key); this only relaxes browser-origin checks, not transport
    # access. Set AUDIOMIND_CORS_ORIGIN_REGEX="" to disable and go back to the
    # exact allowlist only.
    cors_origin_regex: str = r"https://.*\.vercel\.app"

    # License
    license_key: str = ""  # AUDIOMIND_LICENSE_KEY env var

    # Auth fail-closed switch. The fixed DEV identity is reachable only when
    # this is explicitly true AND Supabase is unavailable. Production must
    # leave it false: a token that cannot be validated is then a 503, never a
    # user. Local development without Supabase may set it explicitly. NOTE
    # (P0-3.4.7): this flag is a dev-identity switch ONLY. Environment policy
    # (durability, readiness mandatory set) is derived from ``environment``,
    # never from this flag.
    allow_dev_auth: bool = False  # AUDIOMIND_ALLOW_DEV_AUTH

    # Explicit environment contract (P0-3.4.7). Valid values: development /
    # test / production. The ABSENT variable defaults to ``production`` (fail
    # safe: a deployment that sets nothing must still require a durable job
    # store). An invalid value fails boot with a validation error instead of
    # silently coercing. The job-store durability policy and the readiness
    # "mandatory dependencies" set are derived from this value, never from the
    # auth flag above.
    environment: Literal["development", "test", "production"] = Field(
        default="production",
        validation_alias=AliasChoices("AUDIOMIND_ENVIRONMENT"),
    )

    # Durability policy for job state (P0-3.4.6, re-keyed by the environment
    # in P0-3.4.7). ``None`` derives it from the environment: production
    # requires a durable job store, development/test may use the in-memory
    # fallback. Set it explicitly to override that derivation without touching
    # the environment (e.g. a staging box that opts out).
    job_store_require_durable: bool | None = Field(
        default=None,
        validation_alias=AliasChoices("AUDIOMIND_JOB_STORE_REQUIRE_DURABLE"),
    )

    # ── Client demo mode ────────────────────────────────────────────────
    # All demo knobs default to the historic "master all presets" behavior
    # so a deployment that sets no env vars is byte-for-byte the same as
    # before this feature. The demo deployment (Vercel/Railway) overrides:
    #   AUDIOMIND_PRERENDER_MODE=on_demand          (no automatic preset DSP)
    #   AUDIOMIND_MAX_CONCURRENT_DSP=1              (serialize heavy DSP)
    #   AUDIOMIND_DEMO_MAX_DURATION_SECONDS=240     (demo upload cap: 4 min)
    #   AUDIOMIND_MAX_FILE_SIZE_MB=100              (demo covers 4-min PCM24
    #                                                44.1k stereo ≈ 63.5 MB)
    #   AUDIOMIND_SESSION_TTL_MINUTES=60            (prunes idle sessions without asset refs)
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
    # Public base URL of the bucket (r2.dev or a custom domain). Only used to
    # build shareable links; a private bucket can still be served through
    # presigned URLs, which need no public domain at all.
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

    # ── Readiness probes (P0-2 Entrega 2) ────────────────────────────────
    # /api/health/ready es 100% informativo: jamás gatea operaciones de
    # negocio. Los probes corren en un executor PROPIO con tope de 5 workers
    # (ver api/health_ready.py), nunca en demo_guard.DSP_THREAD_POOL.
    #
    # Deadline total (wall-clock) de una petición de readiness: al vencer,
    # los probes sin terminar se reportan "unknown" y la respuesta vuelve.
    ready_deadline_seconds: float = 5.0
    # Capacidad del pool de probes. El executor techoa este valor en 5:
    # cinco es el máximo de workers, no un default ampliable.
    ready_max_concurrent_probes: int = 5
    # Timeout REAL de la operación de red del probe de Supabase (httpx) y
    # base del watchdog de slots atascados (3× este valor).
    ready_probe_hard_timeout_seconds: float = 4.0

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
