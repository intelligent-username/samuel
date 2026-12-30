import asyncio
import logging
import shutil
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import engine, get_db
from app.models import Base
from app.routers import auth, generate, github, history, resume

logger = logging.getLogger(__name__)


async def cleanup_debug_files() -> None:
    """Background task to delete debug files/directories older than 24 hours."""
    while True:
        try:
            debug_dir = Path(settings.debug_dir)
            if debug_dir.exists():
                now = time.time()
                for item in debug_dir.iterdir():
                    try:
                        if item.is_dir():
                            mtime = item.stat().st_mtime
                            # 24 hours = 86400 seconds
                            if now - mtime > 86400:
                                shutil.rmtree(item)
                                logger.info("Cleaned up old debug directory: %s", item)
                        elif item.is_file() and item.suffix == ".json":
                            mtime = item.stat().st_mtime
                            if now - mtime > 86400:
                                item.unlink()
                                logger.info("Cleaned up old debug file: %s", item)
                    except Exception as sub_err:
                        logger.error("Failed to clean debug item: %s", type(sub_err).__name__)
        except Exception as e:
            logger.error("Error in debug cleanup task: %s", type(e).__name__)
        await asyncio.sleep(3600)  # run every hour


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    cleanup_task = asyncio.create_task(cleanup_debug_files())
    try:
        debug_dir = Path(settings.debug_dir)
        if debug_dir.exists():
            for f in debug_dir.iterdir():
                if f.is_file() and f.suffix == ".json":
                    f.unlink()
    except Exception as cleanup_err:
        logger.error("Initial debug cleanup failed: %s", type(cleanup_err).__name__)

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # Unified wiring: keep "llm" name, ATSLLMAdapter delegates to unified ATS engine.
    try:
        from app.services.ats_llm_adapter import ATSLLMAdapter
        from app.services.ats_registry import registry

        registry.register("llm", ATSLLMAdapter())
    except Exception as e:
        logger.warning("ATS registry init failed: %s", type(e).__name__)

    # Startup banner — clear host addresses (0.0.0.0 is inside container, show localhost for user)
    banner = (
        "\n"
        "  Samuel ready\n"
        "  ──────────────────────────────────────\n"
        "  Frontend → http://localhost:3000\n"
        "  Backend  → http://localhost:8000  (health: /health)\n"
        "  Database → postgresql://samuel:***@localhost:5432/samuel (container: db:5432)\n"
        "  ──────────────────────────────────────\n"
    )
    logger.info(banner)

    yield

    # Cancel background task on shutdown
    cleanup_task.cancel()
    try:
        await cleanup_task
    except asyncio.CancelledError:
        pass


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_origin_regex=r"http://localhost:\d+",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"],
    max_age=600,
)

app.include_router(auth.router)
app.include_router(github.router)
app.include_router(resume.router)
app.include_router(generate.router)
app.include_router(history.router)


@app.get("/health")
async def health(db: AsyncSession = Depends(get_db)) -> dict:
    try:
        await db.execute(text("SELECT 1"))
        return {"status": "ok", "database": "connected"}
    except Exception as e:
        logger.warning("Database connectivity failed: %s", type(e).__name__)
        raise HTTPException(status_code=503, detail="Database connectivity failed") from e
