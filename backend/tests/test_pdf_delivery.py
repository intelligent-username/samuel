"""Owner-only selected resume delivery and cached replay."""

import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from app.routers import generate
from app.services.pdf_extractor import pdf_matches_text
from app.services.pdf_renderer import _render_with_fitz

SELECTED = "## Skills\nPython\n\n## Projects\nSelected project"
OTHER = "## Skills\nRuby\n\n## Projects\nUnrelated project"


def fake_generation():
    scores = [62, 79, 71, 79, 65]
    return SimpleNamespace(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        title="Selected",
        status="completed",
        rewritten_resume_text=SELECTED,
        pdf_content=_render_with_fitz(SELECTED),
        resume=SimpleNamespace(pdf_content=_render_with_fitz(OTHER)),
        ats_report={"score": 79},
        ats_scores=scores,
        ats_exit_reason="max_iterations",
        iterations=[{"iteration": i, "score": score} for i, score in enumerate(scores, 1)],
    )


def fake_session(generation):
    db = MagicMock()

    async def execute(statement):
        values = list(statement.compile().params.values())
        found = generation if generation.id in values and generation.user_id in values else None
        return SimpleNamespace(scalar_one_or_none=lambda: found)

    db.execute = AsyncMock(side_effect=execute)
    db.commit = AsyncMock()
    return db


def fake_request(download=False):
    return SimpleNamespace(
        headers={"origin": "https://untrusted.example"},
        query_params={"download": "true"} if download else {},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("route", [generate.download_pdf, generate.preview_html, generate.stream_generation])
async def test_anonymous_denied_before_lookup(monkeypatch, route):
    generation = fake_generation()
    db = fake_session(generation)
    monkeypatch.setattr(generate, "get_session_user_id", lambda request: None)
    with pytest.raises(HTTPException) as exc:
        await route(generation.id, fake_request(), db)
    assert exc.value.status_code == 401
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("route", [generate.download_pdf, generate.preview_html, generate.stream_generation])
async def test_non_owner_and_missing_denied(monkeypatch, route):
    generation = fake_generation()
    db = fake_session(generation)
    monkeypatch.setattr(generate, "get_session_user_id", lambda request: uuid.uuid4())
    with pytest.raises(HTTPException) as exc:
        await route(generation.id, fake_request(), db)
    assert exc.value.status_code == 404
    monkeypatch.setattr(generate, "get_session_user_id", lambda request: generation.user_id)
    with pytest.raises(HTTPException) as exc:
        await route(uuid.uuid4(), fake_request(), db)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("download", [False, True])
async def test_owner_receives_selected_pdf(monkeypatch, download):
    generation = fake_generation()
    db = fake_session(generation)
    monkeypatch.setattr(generate, "get_session_user_id", lambda request: generation.user_id)
    response = await generate.download_pdf(generation.id, fake_request(download), db)
    assert response.body == generation.pdf_content
    assert pdf_matches_text(response.body, SELECTED)
    assert response.headers["content-disposition"].startswith("attachment" if download else "inline")
    assert "access-control-allow-origin" not in response.headers
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["missing", "unrelated", "clipped"])
async def test_invalid_stored_pdf_renders_selected_text(monkeypatch, kind):
    generation = fake_generation()
    generation.pdf_content = {
        "missing": None,
        "unrelated": _render_with_fitz(OTHER),
        "clipped": _render_with_fitz("## Skills\nPython"),
    }[kind]
    db = fake_session(generation)
    monkeypatch.setattr(generate, "get_session_user_id", lambda request: generation.user_id)
    render = MagicMock(side_effect=_render_with_fitz)
    monkeypatch.setattr("app.services.pdf_renderer.render_resume_to_pdf", render)
    response = await generate.download_pdf(generation.id, fake_request(), db)
    assert pdf_matches_text(response.body, SELECTED)
    assert not pdf_matches_text(response.body, OTHER)
    render.assert_called_once_with(SELECTED)
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_unavailable_pdf_returns_503(monkeypatch):
    generation = fake_generation()
    generation.pdf_content = _render_with_fitz(OTHER)
    db = fake_session(generation)
    monkeypatch.setattr(generate, "get_session_user_id", lambda request: generation.user_id)
    monkeypatch.setattr("app.services.pdf_renderer.render_resume_to_pdf", lambda text: b"")
    with pytest.raises(HTTPException) as exc:
        await generate.download_pdf(generation.id, fake_request(), db)
    assert exc.value.status_code == 503
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_owner_preview_and_cached_replay(monkeypatch):
    generation = fake_generation()
    db = fake_session(generation)
    monkeypatch.setattr(generate, "get_session_user_id", lambda request: generation.user_id)
    preview = await generate.preview_html(generation.id, fake_request(), db)
    assert b"Selected project" in preview.body
    assert b"Unrelated project" not in preview.body
    assert "access-control-allow-origin" not in preview.headers
    response = await generate.stream_generation(generation.id, fake_request(), db)
    assert "access-control-allow-origin" not in response.headers
    events = [event async for event in response.body_iterator]
    done = next(event for event in events if event["event"] == "done")
    payload = json.loads(done["data"])
    assert payload["ats_score"] == 79
    assert payload["ats_scores"] == generation.ats_scores
    assert payload["iterations"] == generation.iterations
    assert payload["rewritten_resume"] == SELECTED
