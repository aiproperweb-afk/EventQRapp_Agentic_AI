# syntax=docker/dockerfile:1
# EventQRapp Agentic AI - FastAPI + LangGraph service (entry point: app.main:app)

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first: this layer is rebuilt only when requirements.txt changes.
# (All dependencies publish wheels for Python 3.12, so no compiler or system packages are needed.)
COPY requirements.txt ./
# requirements.txt also lists development tools (pytest, pytest-asyncio, ipykernel, ruff). Nothing under app/ imports them,
# so they are left out of the image (about 90 MB less); requirements.txt itself stays the single list of versions.
RUN grep -v -E '^(pytest|pytest-asyncio|ipykernel|ruff)[<>=]' requirements.txt > requirements.runtime.txt \
    && pip install -r requirements.runtime.txt \
    && rm requirements.runtime.txt

# Application source (what is copied is controlled by .dockerignore; .env is never included)
COPY app ./app

# Unprivileged user
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && chown -R app:app /app
USER app

EXPOSE 8000

# One worker on purpose: the per-person rate limits (app/api/limits.py) are counted in memory per process,
# so several workers would each allow the full limit.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
