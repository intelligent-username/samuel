"""Owner-only selected resume delivery and cached replay."""

import asyncio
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


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "active"),
    [("pending", True), ("running", False), ("failed", False), ("completed", False)],
)
async def test_stream_rejects_active_or_nonpending_generation(monkeypatch, status, active):
    generation = fake_generation()
    generation.status = status
    generation.rewritten_resume_text = None
    tasks = {generation.id: asyncio.current_task()} if active else {}
    monkeypatch.setattr(generate, "active_generation_tasks", tasks)
    monkeypatch.setattr(generate, "get_session_user_id", lambda request: generation.user_id)
    db = fake_session(generation)

    with pytest.raises(HTTPException) as exc:
        await generate.stream_generation(generation.id, fake_request(), db)

    assert exc.value.status_code == 409
    assert db.execute.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("loser_late", [False, True])
async def test_pending_stream_race_runs_once_and_closes_loser(monkeypatch, loser_late):
    generation = fake_generation()
    generation.status = "pending"
    generation.ats_threshold = 80
    generation.ats_max_iterations = 5
    stale = SimpleNamespace(**vars(generation))
    retry = SimpleNamespace(**vars(generation))
    retry.status = "pending"
    retry.rewritten_resume_text = None
    user = SimpleNamespace(openrouter_api_key=None)
    db = MagicMock()
    db.execute = AsyncMock(side_effect=[
        SimpleNamespace(scalar_one_or_none=lambda: generation),
        SimpleNamespace(scalar_one_or_none=lambda: user),
        SimpleNamespace(scalar_one_or_none=lambda: stale),
        SimpleNamespace(scalar_one_or_none=lambda: user),
        SimpleNamespace(scalar_one_or_none=lambda: retry),
        SimpleNamespace(scalar_one_or_none=lambda: user),
    ])
    clients = [SimpleNamespace(close=AsyncMock()) for _ in range(3)]
    client_factory = MagicMock(side_effect=clients)
    runs = []

    class FakeOrchestrator:
        def __init__(self, generation_id, llm, session, ats_provider=None):
            self.llm = llm

        async def run_with_ats_loop(self, ats_threshold, ats_max_iterations):
            runs.append(self.llm)
            yield {"event": "step-start", "data": "started"}
            yield {"event": "done", "data": "finished"}

    tasks = {}
    monkeypatch.setattr(generate, "active_generation_tasks", tasks)
    monkeypatch.setattr(generate, "get_session_user_id", lambda request: generation.user_id)
    monkeypatch.setattr(generate, "settings", SimpleNamespace(
        openrouter_api_key="fake", openrouter_key="", groq_api_key=""
    ))
    monkeypatch.setattr(generate, "LLMClient", client_factory)
    monkeypatch.setattr(generate, "Orchestrator", FakeOrchestrator)

    winner = await generate.stream_generation(generation.id, fake_request(), db)
    loser = await generate.stream_generation(generation.id, fake_request(), db)
    assert tasks == {}
    assert await anext(winner.body_iterator) == {"event": "step-start", "data": "started"}
    registered = tasks[generation.id]
    assert registered is asyncio.current_task()
    if not loser_late:
        assert [event async for event in loser.body_iterator] == []
        clients[1].close.assert_awaited_once()
        clients[0].close.assert_not_awaited()
        assert tasks == {generation.id: registered}
    assert [event async for event in winner.body_iterator] == [{"event": "done", "data": "finished"}]
    assert tasks == {}
    clients[0].close.assert_awaited_once()
    if loser_late:
        assert [event async for event in loser.body_iterator] == []
    assert tasks == {}
    assert runs == [clients[0]]
    clients[1].close.assert_awaited_once()

    response = await generate.stream_generation(retry.id, fake_request(), db)
    assert await anext(response.body_iterator) == {"event": "step-start", "data": "started"}
    assert tasks[retry.id] is asyncio.current_task()
    assert [event async for event in response.body_iterator] == [{"event": "done", "data": "finished"}]
    assert runs == [clients[0], clients[2]]
    assert tasks == {}
    clients[2].close.assert_awaited_once()
