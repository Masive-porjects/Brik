import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from audiomind.api.ab_review import router as ab_review_router
from audiomind.api.admin_usage import router as admin_usage_router
from audiomind.api.agent import router as agent_router
from audiomind.api.batch import router as batch_router
from audiomind.api.brik_ai import router as brik_ai_router
from audiomind.api.delivery import router as delivery_router
from audiomind.api.jobs import router as jobs_router
from audiomind.api.library import router as library_router
from audiomind.api.license import router as license_router
from audiomind.api.mastering import router as mastering_router
from audiomind.api.mix import router as mix_router
from audiomind.api.preview import router as preview_router
from audiomind.api.project_album import router as project_album_router
from audiomind.api.project_dsp import router as project_dsp_router
from audiomind.api.project_jobs_api import router as project_jobs_api_router
from audiomind.api.project_media import router as project_media_router
from audiomind.api.project_preview import router as project_preview_router
from audiomind.api.project_sessions import router as project_sessions_router
from audiomind.api.project_stems import router as project_stems_router
from audiomind.api.projects import router as projects_router
from audiomind.api.songstarter import router as songstarter_router
from audiomind.api.splitter import router as splitter_router
from audiomind.api.upload import router as upload_router
from audiomind.config import docs_urls, settings
from audiomind.middleware.body_limit import BodySizeLimitMiddleware
from audiomind.services import demo_guard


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
    if settings.session_ttl_minutes > 0:
        threading.Thread(
            target=_ttl_janitor_loop, daemon=True, name="session-ttl-janitor"
        ).start()
    yield


app = FastAPI(
    title=settings.app_name,
    description="AI-powered audio mastering studio",
    version="0.1.0",
    lifespan=lifespan,
    **docs_urls(settings.environment),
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
    # The mix analysis and preview window headers: browsers cannot read custom response
    # headers cross-origin (studio :3000 → backend :8000) without this.
    expose_headers=["X-Mix-Result", "X-Preview-Start", "X-Preview-Duration"],
)

app.include_router(upload_router, prefix="/api")
# mix_router MUST be registered before mastering_router: the literal
# GET /session/{id}/audio/mix would otherwise lose to mastering's
# parameterized /session/{id}/audio/{audio_type} (Starlette matches in
# registration order — see mastering.py's "literal beats parameter" note).
app.include_router(mix_router, prefix="/api")
app.include_router(mastering_router, prefix="/api")
app.include_router(preview_router, prefix="/api")
app.include_router(delivery_router, prefix="/api")
app.include_router(license_router, prefix="/api")
app.include_router(splitter_router, prefix="/api")
app.include_router(songstarter_router, prefix="/api")
app.include_router(batch_router, prefix="/api")
app.include_router(jobs_router, prefix="/api")
app.include_router(projects_router, prefix="/api")
app.include_router(project_sessions_router, prefix="/api")
app.include_router(project_dsp_router, prefix="/api")
app.include_router(project_preview_router, prefix="/api")
app.include_router(project_media_router, prefix="/api")
app.include_router(project_jobs_api_router, prefix="/api")
app.include_router(project_album_router, prefix="/api")
app.include_router(project_stems_router, prefix="/api")
app.include_router(agent_router, prefix="/api")
app.include_router(brik_ai_router, prefix="/api")
app.include_router(ab_review_router, prefix="/api")
app.include_router(admin_usage_router, prefix="/api")
app.include_router(library_router, prefix="/api")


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
