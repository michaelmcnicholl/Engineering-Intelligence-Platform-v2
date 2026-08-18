from contextlib import asynccontextmanager

from fastapi import FastAPI

from engineering_intelligence.api.context import router as context_router
from engineering_intelligence.api.graph import router as graph_router
from engineering_intelligence.api.memory import router as memory_router
from engineering_intelligence.api.okf import router as okf_router
from engineering_intelligence.api.repositories import router as repository_router
from engineering_intelligence.api.skills import router as skills_router
from engineering_intelligence.api.webhooks import router as webhook_router
from engineering_intelligence.config import get_settings
from engineering_intelligence.dependencies import get_store


@asynccontextmanager
async def lifespan(_: FastAPI):
    get_settings().ensure_directories()
    get_store()
    yield


app = FastAPI(
    title="Engineering Intelligence Platform",
    version="1.2.0",
    description=(
        "Skills-based engineering intelligence, organisational memory and "
        "policy-aware context assembly for software-delivery agents."
    ),
    lifespan=lifespan,
)
app.include_router(context_router)
app.include_router(graph_router)
app.include_router(webhook_router)
app.include_router(repository_router)
app.include_router(memory_router)
app.include_router(okf_router)
app.include_router(skills_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
