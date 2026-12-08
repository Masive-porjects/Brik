# AudioMind Backend - Python FastAPI service
# Builds the DSP mastering engine with all dependencies

# Python 3.12 is required by librosa 1.0, and it must match the version CI
# installs and pyproject declares: while the image ran 3.11 and development ran
# 3.12, librosa resolved to 0.11 in production and 1.0 locally, and the two
# disagreed about beat detection. tests/test_runtime_python_contract.py keeps
# the three declarations from drifting apart again.
FROM python:3.12-slim AS builder

# Bloque 6B (Paso 4.3): two stages. The compilers and -dev headers some
# dependencies may need to build live only here; the runtime image below gets
# the finished virtualenv and the baked weights, nothing else. The engine has
# no PyTorch: separation runs on ONNX Runtime (demucs-onnx).
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    cmake \
    pkg-config \
    libsndfile1-dev \
    libsox-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
RUN python -m venv /opt/venv

# Third-party dependencies come from the frozen uv.lock, the versions pytest,
# ruff and mypy check. `pip install -e .` used to resolve pyproject's open
# ranges on build day: the 2026-12-04 develop image got fastapi 0.165.1 with
# opentelemetry-api 1.46.0 and answered 500 on every route
# (tests/test_image_dependency_lock.py). The lock also pins demucs-onnx 0.3.4.
# This layer only changes with the lock, so source edits reuse it. uv runs from
# the builder's system Python, so it never reaches the virtualenv.
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv==0.11.32 \
    && uv export --frozen --no-dev --no-hashes --no-emit-project -o /tmp/requirements.lock.txt \
    && /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.lock.txt \
    && rm /tmp/requirements.lock.txt

# src/ must be present before the editable install: setuptools discovers the
# package from src/ ([tool.setuptools.packages.find] where = ["src"]), so
# `pip install -e .` fails if the tree is missing. --no-deps: everything it
# needs is already installed from the lock above. The .pth it writes points at
# /app/src, which the runtime stage copies to the same path.
COPY src/ ./src/
RUN /opt/venv/bin/pip install --no-cache-dir --no-deps -e .

# Prewarm Demucs ONNX weights at build time to avoid runtime downloads
# This must match the precision in config.py (demucs_precision = "fp16weights")
# and the model used in splitter.py (model="htdemucs").
#
# The distribution is called demucs-onnx but it installs the module as
# demucs_onnx, and this step and the app both import that name. 51a18e1 rewrote
# it as `from demucs.onnx import prewarm`, which no package provides, so the
# image build died here on every deploy from 2026-10-22 on, while CI stayed
# green because CI never builds the image.
RUN /opt/venv/bin/python -c "from demucs_onnx import prewarm; baked = prewarm(['htdemucs', 'htdemucs_6s'], precision='fp16weights'); print('baked:', {k: str(v) for k, v in baked.items()})"

# Nothing the service runs: the packages' own test suites and bytecode caches.
RUN find /opt/venv -depth -type d \( -name tests -o -name __pycache__ \) -prune -exec rm -rf {} +


FROM python:3.12-slim

# Runtime system libraries only: ffmpeg decodes uploads (MP3/M4A), libsndfile
# backs soundfile. No compilers, no headers, no package lists.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
# The baked Demucs weights (demucs-onnx keeps them in the Hugging Face cache).
COPY --from=builder /root/.cache/huggingface /root/.cache/huggingface
COPY src/ ./src/
ENV PATH=/opt/venv/bin:$PATH

# Create necessary directories. samples/ is gitignored and excluded by
# .dockerignore (fixtures come from scripts/generate_samples.py), so it is
# created empty instead of copied — `COPY samples/` breaks the build.
RUN mkdir -p uploads outputs projects prebuilt samples

# Environment
# Cloudflare Containers do not inject $PORT (Railway does): pin it so the
# uvicorn CMD default and the orchestrator's defaultPort stay aligned.
# Railway still overrides PORT at runtime when it sets it.
ENV PORT=8000 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    AUDIOMIND_DEMUCS_PRECISION=fp16weights \
    AUDIOMIND_DEMUCS_ISOLATED=true \
    AUDIOMIND_DEMUCS_THREADS=4 \
    AUDIOMIND_DEMUCS_TIMEOUT_SECONDS=1800 \
    AUDIOMIND_MAX_CONCURRENT_DSP=1 \
    AUDIOMIND_PRERENDER_MODE=on_demand \
    AUDIOMIND_DEMO_MAX_DURATION_SECONDS=240 \
    AUDIOMIND_MAX_FILE_SIZE_MB=100 \
    AUDIOMIND_SESSION_TTL_MINUTES=60 \
    AUDIOMIND_SESSION_STORE_BACKEND=auto

# Expose port (Railway sets $PORT)
EXPOSE 8000

# Health check. Railway injects $PORT; the same default as the start command
# keeps a plain `docker run` working.
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD python -c "import os, httpx; httpx.get('http://localhost:' + os.environ.get('PORT', '8000') + '/health', timeout=5).raise_for_status()" || exit 1

# Start command: expands $PORT at runtime (exec keeps uvicorn as PID 1 so it
# receives Railway's SIGTERM on redeploy).
CMD ["sh", "-c", "exec uvicorn audiomind.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]