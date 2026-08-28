# One container that serves the API and both portals.
#
# Three stages, so the image that ships carries neither Node nor a build cache:
#
#   frontend  - builds the React bundle
#   python    - installs the Python dependencies into a virtualenv
#   runtime   - copies both in, and nothing else
#
# torch comes from the CPU index. A GPU is worth having for the Stage C encoder
# and the Stage E planner, and neither is required: every GPU path in this
# repository falls back to CPU (config.preferred_device). Building the CUDA image
# would multiply the size by an order of magnitude for a capability most
# deployments of this will not have. To build a GPU image, change the index URL
# below and add `--gpus all` when running.

# --------------------------------------------------------------------------
FROM node:22-slim AS frontend

WORKDIR /build
# Copied first so a dependency install is cached until the lockfile changes.
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run build

# --------------------------------------------------------------------------
FROM python:3.13-slim AS python

WORKDIR /build
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY requirements.txt ./
RUN pip install -r requirements.txt \
    --extra-index-url https://download.pytorch.org/whl/cpu

# --------------------------------------------------------------------------
FROM python:3.13-slim AS runtime

# libgl and libglib are what OpenCV needs to import; OpenCV is what decodes the
# QR code on a certificate (src/extraction/qr.py). Without them the import fails
# at runtime rather than at build time, which is the worst place to find out.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# A non-root user, because this process accepts uploaded files from students.
RUN useradd --create-home --uid 10001 edurev

WORKDIR /app
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/app/.cache/huggingface

COPY --from=python /opt/venv /opt/venv
COPY --from=frontend /build/dist ./frontend/dist

COPY config.py ./
COPY src/ ./src/
COPY scripts/ ./scripts/
COPY docs/criteria.md docs/design-rules.md docs/data_gaps.md ./docs/

# The SQLite database, the extraction cache and any trained checkpoint live here.
# Mount a volume over it to keep them across a redeploy.
RUN mkdir -p outputs/checkpoints outputs/runs outputs/reports outputs/logs .cache \
    && chown -R edurev:edurev /app

USER edurev

EXPOSE 8000

# No trained classifier is baked in. Stage A falls back to its phrase table
# (src/models/doctype/infer.py), which is a supported state and is logged at
# startup. To ship one, run scripts/train_doctype.py and mount outputs/.
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request as r; r.urlopen('http://127.0.0.1:8000/api/health')" \
    || exit 1

CMD ["uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
