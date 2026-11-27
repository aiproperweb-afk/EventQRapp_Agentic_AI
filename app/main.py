from fastapi import FastAPI

from app.api.routes.agent import router as agent_router
from app.api.routes.approvals import router as approvals_router
from app.api.routes.chat import router as chat_router
from app.api.routes.health import router as health_router

app = FastAPI(
    title="LGPSM Agent Service",
    description="AI-powered event creation agent for LGPSM.",
    version="0.1.0",
)

app.include_router(health_router, prefix="/api")
app.include_router(chat_router, prefix="/api")
app.include_router(agent_router, prefix="/api")
app.include_router(approvals_router, prefix="/api")

@app.get("/", tags=["Root"])
async def root() -> dict[str, str]:
    return {
        "service": "LGPSM Agent Service",
        "docs": "/docs",
    }
