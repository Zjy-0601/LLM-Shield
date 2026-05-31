import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from api.routes.chat_router import router as chat_router
from core.config import settings
from core.redis_client import get_redis
from services.dynamic_filter import shutdown_executor
from services.static_filter import init_blacklist, reload_blacklist, watch_blacklist

_watch_task: asyncio.Task | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _watch_task
    redis = await get_redis()
    await init_blacklist(redis)
    # Start background blacklist file watcher (true hot-reload)
    _watch_task = asyncio.create_task(watch_blacklist(redis, poll_interval=30))
    yield
    # Cleanup
    if _watch_task:
        _watch_task.cancel()
    shutdown_executor()


app = FastAPI(
    title="LLM-Shield",
    description="5-layer defense: rate limiting + static blacklist + fuzzy similarity + semantic ML + output guard. Also: prompt detoxifier + dynamic attack index.",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


app.include_router(chat_router)


@app.get("/health")
async def health_check():
    return {"status": "ok", "service": "LLM-Shield"}


# Mount static frontend AFTER all API routes — must be the last route registration
app.mount("/", StaticFiles(directory="frontend", html=True), name="frontend")

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
