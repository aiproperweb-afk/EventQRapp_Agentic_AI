from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.agent import router as agent_router
from app.api.routes.approvals import router as approvals_router
from app.api.routes.chat import router as chat_router
from app.api.routes.health import router as health_router
from app.api.routes.transcribe import router as transcribe_router
from app.api.routes.tts import router as tts_router
from app.core.config import get_settings
from app.core.logging import configure_logging

configure_logging(get_settings().log_level)

app = FastAPI(
    title="LGPSM Agent Service",
    description="AI-powered event creation agent for LGPSM.",
    version="0.1.0",
)

# a browser may call this service only from the listed web addresses, and only to read and post (sign-in rides in the Authorization header)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip().rstrip("/") for o in get_settings().cors_origins.split(",") if o.strip()],
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(health_router, prefix="/api")
app.include_router(chat_router, prefix="/api")
app.include_router(agent_router, prefix="/api")
app.include_router(approvals_router, prefix="/api")
app.include_router(transcribe_router, prefix="/api")
app.include_router(tts_router, prefix="/api")

@app.get("/", tags=["Root"])
async def root() -> dict[str, str]:
    return {
        "service": "LGPSM Agent Service",
        "docs": "/docs",
    }
