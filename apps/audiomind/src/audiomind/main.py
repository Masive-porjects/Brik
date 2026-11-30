import logging
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from audiomind.api.agent import router as agent_router
from audiomind.api.batch import router as batch_router
from audiomind.api.health_ready import router as health_ready_router
from audiomind.api.jobs import router as jobs_router
from audiomind.api.license import router as license_router
from audiomind.api.mastering import router as mastering_router
from audiomind.api.mix import router as mix_router
from audiomind.api.music_info import router as music_info_router
from audiomind.api.projects import router as projects_router
from audiomind.api.songstarter import router as songstarter_router
from audiomind.api.splitter import router as splitter_router
from audiomind.api.upload import router as upload_router
from audiomind.config import settings
from audiomind.middleware.body_limit import BodySizeLimitMiddleware
from audiomind.services import demo_guard, job_store

logger = logging.getLogger(__name__)


def _ttl_janitor_loop() -> None:

    """Daemon loop pruning idle demo sessions (only when TTL is enabled)."""
    while True:
        time.sleep(60)
        try:
            demo_guard.prune_expired_sessions()
        except Exception:
            pass  # the janitor never dies on a bad prune


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Start the session TTL janitor when demo TTL is configured."""
    # P0-3.4.6/3.4.7: announce the durability policy once, WITHOUT selecting a
    # store. Selection probes Supabase, and boot must never depend on that: a
    # transient network failure at startup would otherwise take down routes
    # that have nothing to do with jobs. The policy decides readiness and the
    # fail-close 503s; it deliberately does not stop the process.
    logger.info(
        "Job store durability policy: environment=%s required=%s "
        "(backend resolves on first use; see /api/health/ready)",
        settings.environment,
        job_store.durability_required(),
    )
    if settings.environment == "production" and settings.allow_dev_auth:
        # P0-3.4.7 environment/auth conflict: the dev identity switch must not
        # coexist with a production durability policy. The policy still holds
        # (fail closed); this is a loud operational warning, not a policy change.
        logger.warning(
            "Environment conflict: AUDIOMIND_ENVIRONMENT=production with "
            "AUDIOMIND_ALLOW_DEV_AUTH=true. The auth flag is a dev-only identity "
            "switch; job-store durability policy follows the environment and "
            "still requires a durable job store.",
        )
    if settings.session_ttl_minutes > 0:
        threading.Thread(
            target=_ttl_janitor_loop, daemon=True, name="session-ttl-janitor"
        ).start()
    yield


def _api_docs_urls() -> tuple[str | None, str | None, str | None]:
    """Expose API docs only in non-production environments.

    ``settings.environment`` defaults to ``production`` and is a validated
    literal, so an unset or invalid environment fails safe.
    """
    if settings.environment == "production":
        return None, None, None
    return "/docs", "/redoc", "/openapi.json"


_docs_url, _redoc_url, _openapi_url = _api_docs_urls()

app = FastAPI(
    title=settings.app_name,
    description="AI-powered audio mastering studio",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=_docs_url,
    redoc_url=_redoc_url,
    openapi_url=_openapi_url,
)

# Reject oversized upload bodies before FastAPI buffers the whole multipart
# (routing calls ``await request.form()`` before the endpoint runs). The limit
# is read per request from settings, so configuration stays authoritative.
# Registered before CORS: the later-added middleware is outermost, so CORS
# decorates the early 413 and the browser can read the message.
app.add_middleware(
    BodySizeLimitMiddleware,
    path_patterns=(
        r"^/api/upload$",
        r"^/api/session/[^/]+/reference-file$",
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_origin_regex=settings.cors_origin_regex or None,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # Only the mix analysis header: browsers cannot read custom response
    # headers cross-origin (studio :3000 → backend :8000) without this.
    expose_headers=["X-Mix-Result"],
)

app.include_router(upload_router, prefix="/api")
# mix_router MUST be registered before mastering_router: the literal
# GET /session/{id}/audio/mix would otherwise lose to mastering's
# parameterized /session/{id}/audio/{audio_type} (Starlette matches in
# registration order — see mastering.py's "literal beats parameter" note).
app.include_router(mix_router, prefix="/api")
app.include_router(mastering_router, prefix="/api")
app.include_router(license_router, prefix="/api")
app.include_router(splitter_router, prefix="/api")
app.include_router(songstarter_router, prefix="/api")
app.include_router(batch_router, prefix="/api")
app.include_router(jobs_router, prefix="/api")
app.include_router(projects_router, prefix="/api")
app.include_router(agent_router, prefix="/api")
app.include_router(music_info_router, prefix="/api")
app.include_router(health_ready_router, prefix="/api")


@app.get("/health")
async def health_check() -> dict[str, str]:
    return {"status": "ok", "service": settings.app_name}


@app.get("/api/demo/stats")
async def demo_stats() -> dict[str, Any]:
    """Read-only demo validation meter (no secrets, no mutation).

    Reports the number of heavy-DSP pipeline executions since process
    start (cache hits never increment it) plus live session state, so
    local validation can prove "DSP executions = 0 after upload" and
    "N DSP for N distinct preset requests" over the real HTTP path.
    """
    from audiomind.api.upload import sessions

    return {
        "service": settings.app_name,
        "demo_max_duration_seconds": settings.demo_max_duration_seconds,
        "max_concurrent_dsp": settings.max_concurrent_dsp,
        "prerender_mode": settings.prerender_mode,
        "max_file_size_mb": settings.max_file_size_mb,
        "session_ttl_minutes": settings.session_ttl_minutes,
        "dsp_executions": demo_guard.dsp_execution_count(),
        "active_sessions": len(sessions),
    }
