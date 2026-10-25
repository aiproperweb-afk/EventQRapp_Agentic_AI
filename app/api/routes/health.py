from fastapi import APIRouter

router = APIRouter(tags=["Health"])


@router.get("/health")
async def health_check() -> dict[str, str]:
    """Return the health status of the LGPSM Agent service."""
    return {
        "status": "ok",
        "service": "lgpsm-agent",
        "version": "0.1.0",
    }
