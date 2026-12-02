"""Health checks: is the process up (`/health`), and can it do its work (`/health/ready`)."""

import time

import httpx
from fastapi import APIRouter, Response

from app.core.config import get_settings
from app.persistence.database import get_mongo_client

router = APIRouter(tags=["Health"])


@router.get("/health")
async def health_check() -> dict[str, str]:
    """Always answers while the process is up, so a short outage elsewhere does not make a host restart a healthy service."""
    return {"status": "ok", "service": "lgpsm-agent", "version": get_settings().app_version}


def _timed(check) -> dict[str, object]:
    started = time.perf_counter()
    try:
        ok = bool(check())
    except Exception:  # noqa: BLE001 - any failure means "not ready"; its text is not shown
        ok = False
    return {"ok": ok, "ms": round((time.perf_counter() - started) * 1000)}


def _database() -> bool:
    get_mongo_client().admin.command("ping")
    return True


def _backend() -> bool:
    # the platform's own liveness address: it answers without signing in
    return httpx.get(f"{str(get_settings().lgpsm_backend_base_url).rstrip('/')}/api/health", timeout=3).status_code == 200


def _model() -> bool:
    settings = get_settings()
    if settings.llm_provider == "google":
        # no request to a paid service just to check a probe: the key and model being set is what is reported
        return settings.production_llm_api_key is not None and settings.llm_model != "gemma2:2b"
    return httpx.get(f"{str(get_settings().llm_base_url).rstrip('/')}/api/tags", timeout=3).status_code == 200


@router.get("/health/ready")
def ready(response: Response) -> dict[str, object]:
    """Ready when the agent's database and the platform answer. The model is reported but not required: without it the rules still
    read the request and ask the questions."""
    checks = {"database": _timed(_database), "platform": _timed(_backend), "model": _timed(_model)}
    ok = bool(checks["database"]["ok"] and checks["platform"]["ok"])
    if not ok:
        response.status_code = 503
    return {"status": "ready" if ok else "not_ready", "checks": checks}
