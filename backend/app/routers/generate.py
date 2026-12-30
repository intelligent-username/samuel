import asyncio
import json
import logging
import re
import urllib.parse
import uuid
import weakref
from functools import lru_cache
from textwrap import dedent

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sse_starlette.sse import EventSourceResponse

from app.config import settings
from app.constants import JD_MAX_CHARS
from app.database import async_session_factory, get_db
from app.models.generation import Generation
from app.models.resume import Resume
from app.models.user import User
from app.orchestrator import Orchestrator
from app.schemas import GenerateRequest, GenerationResponse
from app.services.auth import get_session_user_id
from app.services.encryption import decrypt
from app.services.pdf_extractor import pdf_matches_text
from app.services.pdf_renderer import _text_to_html
from app.utils.llm import LLMClient

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/generate", tags=["generate"])

# Track running generation tasks so they can be cancelled/stopped on demand
active_generation_tasks: dict[uuid.UUID, asyncio.Task] = {}
generation_claims: weakref.WeakValueDictionary[uuid.UUID, asyncio.Event] = weakref.WeakValueDictionary()


def _invalidate_generation_claim(generation_id: uuid.UUID) -> None:
    claim = generation_claims.pop(generation_id, None)
    if claim is not None:
        claim.set()


@router.post("/")
async def start_generation(
    body: GenerateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> GenerationResponse:
    """Create a new generation record (pending) and return its ID for SSE streaming."""
    user_id = get_session_user_id(request)
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    result = await db.execute(select(Resume).where(Resume.id == body.resume_id, Resume.user_id == user_id))
    resume = result.scalar_one_or_none()
    if not resume:
        # Check if resume_id is a previous Generation id
        gen_res = await db.execute(
            select(Generation)
            .where(Generation.id == body.resume_id, Generation.user_id == user_id)
            .options(selectinload(Generation.resume))
        )
        gen = gen_res.scalar_one_or_none()
        if gen:
            resume = gen.resume

    if not resume:
        raise HTTPException(status_code=404, detail="Resume not found")

    import os

    env_key = getattr(settings, "openrouter_api_key", "") or os.environ.get("OPENROUTER_API_KEY", "")
    if not env_key and not user.openrouter_api_key:
        raise HTTPException(status_code=400, detail="OpenRouter API key not configured")

    # Defense in depth — even if schema is bypassed, enforce JD_MAX_CHARS
    jd_text = body.job_description.strip()
    if not jd_text:
        raise HTTPException(status_code=422, detail="Please paste a job description")
    if len(jd_text) > JD_MAX_CHARS:
        raise HTTPException(status_code=422, detail=f"Job description too long (max {JD_MAX_CHARS} characters)")
    # Also handle raw body before strip (if validator not returning stripped)
    if len(body.job_description) > JD_MAX_CHARS:
        raise HTTPException(status_code=422, detail=f"Job description too long (max {JD_MAX_CHARS} characters)")

    generation = Generation(
        user_id=user_id,
        resume_id=resume.id,
        job_description_text=jd_text,  # store stripped/validated value
        ats_threshold=body.ats_threshold,
        ats_max_iterations=body.ats_max_iterations or settings.ats_max_iterations,
        status="pending",
    )
    db.add(generation)
    await db.commit()
    await db.refresh(generation)

    return GenerationResponse.model_validate(generation)


@router.get("/{generation_id}/stream")
async def stream_generation(
    generation_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """SSE stream that runs the skill chain and yields progress events in real time."""
    user_id = get_session_user_id(request)
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")

    # Share a claim across preflights, including delayed lookups.
    claim = generation_claims.setdefault(generation_id, asyncio.Event())
    result = await db.execute(
        select(Generation)
        .where(Generation.id == generation_id, Generation.user_id == user_id)
        .options(selectinload(Generation.resume))
    )
    generation = result.scalar_one_or_none()
    if not generation:
        raise HTTPException(status_code=404, detail="Generation not found")

    # --- Idempotent revisit guard (Issue #1) ---
    if generation.status == "completed" and generation.rewritten_resume_text:
        # Extract ATS score for done payload
        ats_score = 0
        if generation.ats_report and isinstance(generation.ats_report, dict):
            ats_score = generation.ats_report.get("score", 0)
        ats_exit = getattr(generation, "ats_exit_reason", None)
        ats_scores_cached = getattr(generation, "ats_scores", None)
        iterations_cached = getattr(generation, "iterations", None)

        async def cached_event_generator():
            # Replay step-done for all four steps so frontend marks them done instantly.
            # Use synthetic summaries that match orchestrator's format; frontend only uses step key.
            for step in ["jd_parser", "project_matcher", "resume_writer", "ats_checker"]:
                yield {"event": "step-done", "data": json.dumps({"step": step, "summary": "Cached"})}
            # Replay the actual output + done from DB
            yield {"event": "output", "data": generation.rewritten_resume_text}
            yield {"event": "done", "data": json.dumps({
                "generation_id": str(generation.id),
                "ats_score": ats_score,
                "ats_scores": ats_scores_cached,
                "exit_reason": ats_exit,
                "iterations": iterations_cached,
                "rewritten_resume": generation.rewritten_resume_text,  # fallback for Issue #8
                "pdf_url": f"/generate/{generation.id}/download",
            })}

        return EventSourceResponse(cached_event_generator(), headers={"Cache-Control": "no-store"})

    if generation.status != "pending" or generation_id in active_generation_tasks or claim.is_set():
        raise HTTPException(status_code=409, detail="Generation is not available to start")

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    env_key = settings.openrouter_api_key or settings.openrouter_key
    if env_key:
        api_key = env_key
    else:
        if not user.openrouter_api_key:
            raise HTTPException(status_code=400, detail="OpenRouter API key not set")
        try:
            api_key = decrypt(user.openrouter_api_key)
        except Exception as e:
            logger.error("Key decryption failed: %s", type(e).__name__)
            raise HTTPException(status_code=500, detail="Failed to decrypt stored API key") from e

    llm = LLMClient(api_key, groq_api_key=getattr(settings, "groq_api_key", "") or None)
    try:
        from app.services.ats_registry import registry

        ats_provider = registry.get_default()
    except Exception as exc:
        logger.warning("ATS provider unavailable: %s", type(exc).__name__)
        ats_provider = None
    orchestrator = Orchestrator(generation_id, llm, db, ats_provider=ats_provider)

    async def event_generator():
        current_task = asyncio.current_task()
        if generation_id in active_generation_tasks or claim.is_set() or current_task is None:
            await llm.close()
            return
        claim.set()
        active_generation_tasks[generation_id] = current_task
        try:
            async for event in orchestrator.run_with_ats_loop(
                ats_threshold=generation.ats_threshold, ats_max_iterations=generation.ats_max_iterations
            ):
                if isinstance(event.get("data"), (dict, list)):
                    event["data"] = json.dumps(event["data"])
                yield event
        except asyncio.CancelledError:
            logger.info("generation %s was stopped/cancelled by user", generation_id)
            try:
                async with async_session_factory() as cancel_db:
                    res = await cancel_db.execute(select(Generation).where(Generation.id == generation_id))
                    gen = res.scalar_one_or_none()
                    if gen and gen.status != "completed":
                        gen.status = "failed"
                        await cancel_db.commit()
            except Exception as exc:
                logger.error("Failed to persist cancellation: %s", type(exc).__name__)
            yield {"event": "error", "data": json.dumps({"message": "Generation stopped by user"})}
            raise
        except Exception as e:
            logger.error("Generation failed: %s", type(e).__name__)
            # Session may be tainted -> rollback first, then use fresh session to persist failed
            try:
                await db.rollback()
            except Exception as exc:
                logger.error("Generation rollback failed: %s", type(exc).__name__)
            try:
                async with async_session_factory() as retry_db:
                    result2 = await retry_db.execute(select(Generation).where(Generation.id == generation_id))
                    gen = result2.scalar_one_or_none()
                    if gen and gen.status != "completed":
                        gen.status = "failed"
                        await retry_db.commit()
            except Exception as exc:
                logger.error("Failed to persist generation status: %s", type(exc).__name__)
            yield {"event": "error", "data": json.dumps({"message": "Generation failed"})}
        finally:
            if active_generation_tasks.get(generation_id) is current_task:
                active_generation_tasks.pop(generation_id, None)
            if generation_claims.get(generation_id) is claim:
                generation_claims.pop(generation_id, None)
            await llm.close()

    return EventSourceResponse(event_generator(), headers={"Cache-Control": "no-store"})


@router.post("/{generation_id}/stop")
async def stop_generation(
    generation_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> GenerationResponse:
    """Stop a running generation, cancel LLM requests, and mark as failed."""
    user_id = get_session_user_id(request)
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")

    result = await db.execute(
        select(Generation).where(Generation.id == generation_id, Generation.user_id == user_id)
    )
    generation = result.scalar_one_or_none()
    if not generation:
        raise HTTPException(status_code=404, detail="Generation not found")

    # Cancel active asyncio task if running
    _invalidate_generation_claim(generation_id)
    task = active_generation_tasks.pop(generation_id, None)
    if task and not task.done():
        task.cancel()

    generation.status = "failed"
    await db.commit()
    await db.refresh(generation)

    return GenerationResponse.model_validate(generation)


@router.post("/{generation_id}/retry")
async def retry_generation(
    generation_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> GenerationResponse:
    """Reset a failed generation back to pending so it can be re-run."""
    user_id = get_session_user_id(request)
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")

    result = await db.execute(
        select(Generation).where(Generation.id == generation_id, Generation.user_id == user_id)
    )
    generation = result.scalar_one_or_none()
    if not generation:
        raise HTTPException(status_code=404, detail="Generation not found")

    # Cancel any previous task if lingering
    _invalidate_generation_claim(generation_id)
    task = active_generation_tasks.pop(generation_id, None)
    if task and not task.done():
        task.cancel()

    generation.status = "pending"
    generation.rewritten_resume_text = None
    generation.ats_report = None
    generation.completed_at = None
    await db.commit()
    await db.refresh(generation)

    return GenerationResponse.model_validate(generation)


@router.get("/{generation_id}/download")
async def download_pdf(
    generation_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Send a verified PDF of the selected resume."""
    user_id = get_session_user_id(request)
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    result = await db.execute(
        select(Generation).where(Generation.id == generation_id, Generation.user_id == user_id)
    )
    generation = result.scalar_one_or_none()
    if not generation:
        raise HTTPException(status_code=404, detail="Generation not found")

    if generation.status != "completed":
        raise HTTPException(status_code=400, detail="Generation not completed yet")

    if not generation.rewritten_resume_text:
        raise HTTPException(status_code=400, detail="No rewritten resume available")

    pdf_bytes = await _verified_pdf(generation.pdf_content, generation.rewritten_resume_text)
    filename = _sanitize_pdf_filename(generation.title)
    ascii_filename = filename.encode("ascii", "ignore").decode("ascii").strip(". ") or "generated_resume.pdf"
    encoded_filename = urllib.parse.quote(filename, safe="")
    is_download = request.query_params.get("download", "").lower() in ("true", "1")
    disposition = "attachment" if is_download else "inline"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f'{disposition}; filename="{ascii_filename}"; filename*=UTF-8\'\'{encoded_filename}'
            ),
            "Cache-Control": "no-store",
        },
    )


@router.get("/{generation_id}/preview-html")
async def preview_html(
    generation_id: uuid.UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Return styled HTML for the selected text."""
    user_id = get_session_user_id(request)
    if not user_id:
        raise HTTPException(status_code=401, detail="Not authenticated")
    result = await db.execute(
        select(Generation).where(Generation.id == generation_id, Generation.user_id == user_id)
    )
    generation = result.scalar_one_or_none()
    if not generation:
        raise HTTPException(status_code=404, detail="Generation not found")

    if generation.status != "completed":
        raise HTTPException(status_code=400, detail="Generation not completed yet")
    if not generation.rewritten_resume_text:
        raise HTTPException(status_code=400, detail="No rewritten resume available")

    resume_html = _text_to_html(generation.rewritten_resume_text)
    html_content = dedent(f"""
        <!DOCTYPE html>
        <html>
        <head>
          <meta charset="utf-8">
          <style>
            * {{ box-sizing: border-box; }}
            html, body {{
              margin: 0;
              padding: 0;
              background: #ffffff;
              color: #111827;
            }}
            body {{
              font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
              font-size: 10.5pt;
              line-height: 1.55;
              padding: 2.25rem 2.5rem;
              color: #1a1a1a;
            }}
            h1 {{ font-size: 18pt; font-weight: 800; margin: 0 0 6pt; color: #111827; letter-spacing: -0.02em; }}
            h2 {{
              font-size: 12pt;
              font-weight: 700;
              border-bottom: 1.5px solid #111827;
              padding-bottom: 3pt;
              margin-top: 16pt;
              margin-bottom: 7pt;
              color: #111827;
              letter-spacing: 0.02em;
              text-transform: uppercase;
            }}
            h3 {{ font-size: 10.5pt; font-weight: 700; margin: 9pt 0 2pt; color: #1f2937; }}
            ul {{ margin: 4pt 0 6pt; padding-left: 18pt; }}
            li {{ margin-bottom: 2.5pt; color: #2d3748; }}
            p {{ margin: 3pt 0; color: #2d3748; }}
            .section {{ margin-bottom: 12pt; }}
          </style>
        </head>
        <body>
          {resume_html}
        </body>
        </html>
    """)
    return Response(
        content=html_content,
        media_type="text/html",
        headers={"Cache-Control": "no-store"},
    )


async def _verified_pdf(pdf_bytes: bytes | None, text: str) -> bytes:
    from app.services.pdf_renderer import render_resume_to_pdf

    try:
        if pdf_bytes and await asyncio.to_thread(pdf_matches_text, pdf_bytes, text):
            return pdf_bytes
        rendered = await asyncio.to_thread(render_resume_to_pdf, text)
        if rendered and await asyncio.to_thread(pdf_matches_text, rendered, text):
            return rendered
    except Exception as exc:
        logger.error("PDF delivery failed: %s", type(exc).__name__)
    raise HTTPException(status_code=503, detail="Resume PDF unavailable")


@lru_cache(maxsize=128)
def _sanitize_pdf_filename(title: str | None) -> str:
    """Build a safe PDF filename from the generation title.

    Strips path separators and reserved chars, trims dots and spaces,
    appends .pdf when missing. Falls back to generated_resume.pdf."""
    if not title or not title.strip():
        return "generated_resume.pdf"
    safe = re.sub(r'[/\\:*?"<>|\x00-\x1f\x7f]', "", title.strip())
    safe = safe.strip(". ")
    if not safe:
        return "generated_resume.pdf"
    if not safe.lower().endswith(".pdf"):
        safe += ".pdf"
    return safe
