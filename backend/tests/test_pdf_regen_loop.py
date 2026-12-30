"""Best-candidate and PDF consistency regressions."""

import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.orchestrator import Orchestrator
from app.schemas import JDRequirements
from app.schemas.ats import ATSResult
from app.services.ats_base import ATEvaluationError, ATSProvider
from app.services.pdf_extractor import extract_sections, pdf_matches_text
from app.services.pdf_renderer import _render_with_fitz
from app.skills.project_matcher import RepositoryRankings
from app.skills.resume_writer import ProjectsDraft, SkillsDraft


class SequenceProvider(ATSProvider):
    def __init__(self, scores):
        self.scores = iter(scores)
        self.seen = []

    @property
    def provider_name(self):
        return "sequence"

    async def evaluate(self, pdf_bytes, job_description, resume_text=None):
        self.seen.append((pdf_bytes, resume_text))
        score = next(self.scores)
        if score is None:
            raise ATEvaluationError()
        attempt = len(self.seen)
        return ATSResult(score=score, details={"attempt": attempt, "missing_keywords": [f"gap-{attempt}"]})


def setup_loop(monkeypatch, scores):
    generation = MagicMock()
    generation.job_description_text = "Python developer"
    generation.ats_exit_reason = None
    original = "## Skills\nOriginal\n\n## Projects\nOriginal project"
    sections = {"skills": "Original", "projects": "Original project"}
    context = (generation, MagicMock(), original, sections, [], None)
    monkeypatch.setattr(Orchestrator, "_load_context", AsyncMock(return_value=context))
    monkeypatch.setattr("app.orchestrator.should_early_break", lambda *args, **kwargs: False)
    writer = MagicMock()
    counter = iter(range(2, 20))

    async def rewrite(**kwargs):
        return {"skills": f"Attempt {next(counter)}", "projects": "Original project"}

    writer.run = AsyncMock(side_effect=rewrite)

    async def steps(self, generation, repos, sections, out, *args, **kwargs):
        out.update({
            "jd_requirements": {},
            "jd_req_dict": {},
            "ranked_projects": [],
            "writer": writer,
            "new_skills": "Attempt 1",
            "new_projects": "Original project",
            "full_rewritten_text": "## Skills\nAttempt 1\n\n## Projects\nOriginal project",
        })
        yield {"event": "step-done", "data": json.dumps({"step": "resume_writer"})}

    async def render(self, original_pdf, new_skills, new_projects, full_text, **kwargs):
        return full_text.encode()

    monkeypatch.setattr(Orchestrator, "_run_steps_1_3", steps)
    monkeypatch.setattr(Orchestrator, "_render_pdf_bytes", render)
    provider = SequenceProvider(scores)
    provider.writer = writer
    provider.original = original
    db = MagicMock()
    db.commit = AsyncMock()
    return Orchestrator(uuid.uuid4(), MagicMock(), db, ats_provider=provider), generation, provider


@pytest.mark.asyncio
async def test_best_attempt_keeps_first_tie_and_full_history(monkeypatch):
    scores = [62, 79, 71, 79, 65]
    orch, generation, provider = setup_loop(monkeypatch, scores)
    events = [event async for event in orch.run_with_ats_loop(90, 5)]
    evaluations = [json.loads(e["data"]) for e in events if e["event"] == "ats_evaluation"]
    done = json.loads(next(e["data"] for e in events if e["event"] == "done"))
    assert [item["score"] for item in evaluations] == scores
    assert [item["will_retry"] for item in evaluations] == [True, True, True, True, False]
    assert generation.ats_scores == done["ats_scores"] == scores
    assert generation.iterations == done["iterations"] == [
        {"iteration": i, "score": score} for i, score in enumerate(scores, 1)
    ]
    assert done["ats_score"] == generation.ats_report["score"] == 79
    assert generation.ats_report["details"]["attempt"] == 2
    assert generation.rewritten_resume_text == done["rewritten_resume"] == provider.seen[1][1]
    assert generation.pdf_content == provider.seen[1][0]
    assert generation.pdf_content == generation.rewritten_resume_text.encode()
    assert len({text for _, text in provider.seen}) == 5
    retry_calls = [call.kwargs for call in provider.writer.run.await_args_list]
    assert [call["skills_section"] for call in retry_calls] == [
        "Attempt 1", "Attempt 2", "Attempt 2", "Attempt 2",
    ]
    assert all(call["source_text"] == provider.original for call in retry_calls)
    assert all("gap-2" in call["ats_feedback"] for call in retry_calls[1:])


@pytest.mark.asyncio
async def test_failed_evaluation_cannot_win_zero_score_tie(monkeypatch):
    orch, generation, provider = setup_loop(monkeypatch, [None, 0, 0, 0, 0])
    events = [event async for event in orch.run_with_ats_loop(90, 5)]
    evaluations = [json.loads(e["data"]) for e in events if e["event"] == "ats_evaluation"]
    assert [item["score"] for item in evaluations] == [0] * 5
    assert generation.ats_report["details"]["attempt"] == 2
    assert generation.rewritten_resume_text == provider.seen[1][1]
    assert generation.pdf_content == provider.seen[1][0]


@pytest.mark.asyncio
async def test_all_evaluations_failed_do_not_complete(monkeypatch):
    orch, generation, provider = setup_loop(monkeypatch, [None] * 5)
    events = []
    with pytest.raises(RuntimeError):
        async for event in orch.run_with_ats_loop(90, 5):
            events.append(event)
    assert len(provider.seen) == 5
    assert generation.status != "completed"
    assert not any(event["event"] == "done" for event in events)


@pytest.mark.asyncio
@pytest.mark.parametrize("fallback_valid", [True, False])
async def test_real_render_rejects_bad_in_place_pdf(monkeypatch, fallback_valid):
    selected = "## Skills\nPython\n\n## Projects\nSelected project"
    unrelated = "## Skills\nRuby\n\n## Projects\nOther project"
    bad_pdf = _render_with_fitz(unrelated)
    monkeypatch.setattr("app.orchestrator.rewrite_pdf_layout", lambda *args: bad_pdf)
    renderer = MagicMock(side_effect=_render_with_fitz if fallback_valid else lambda text: bad_pdf)
    monkeypatch.setattr("app.services.pdf_renderer.render_resume_to_pdf", renderer)
    orch = Orchestrator(uuid.uuid4(), MagicMock(), MagicMock(), ats_provider=SequenceProvider([]))
    result = await orch._render_pdf_bytes(bad_pdf, "Python", "Selected project", selected)
    renderer.assert_called_once_with(selected)
    if fallback_valid:
        assert result is not None and pdf_matches_text(result, selected)
    else:
        assert result is None


class SyntheticLLM:
    def __init__(self):
        self.calls = []

    async def complete(self, prompt, response_model):
        self.calls.append((response_model, prompt))
        if response_model is JDRequirements:
            return response_model(
                hard_requirements=["python", "sql"], preferred_skills=["pandas"],
                seniority_level="mid", red_flags=[], keywords=["python", "sql", "pandas"],
            )
        if response_model is RepositoryRankings:
            return response_model(rankings=[{"repo_name": "archive", "relevance_score": 0.9}])
        evidence = json.loads(prompt.strip().splitlines()[-1])["evidence"]
        if response_model is SkillsDraft:
            ids = [item["id"] for item in evidence if item["term"].lower() in {"python", "sql"}]
            return response_model(skill_ids=ids)
        assert response_model is ProjectsDraft
        project = next(item for item in evidence if item["title"] == "Audit")
        fact = project["facts"][0]
        return response_model(projects=[{
            "project_id": project["id"],
            "bullets": [{"fact_id": fact["id"], "text": fact["text"]}],
        }])


@pytest.mark.asyncio
async def test_single_pass_with_real_skills_and_deterministic_ats(monkeypatch):
    original = (
        "Skills\nPython\n\nProjects\nAudit\n- Used Postgres to store audit logs."
        "\n\nExperience\nEngineer"
    )
    generation = SimpleNamespace(
        resume=SimpleNamespace(extracted_text=original, pdf_content=None),
        job_description_text="Python SQL and pandas developer",
        status="pending",
    )
    common = {"description": "", "stars": 0, "topics": [], "readme_text": ""}
    public = SimpleNamespace(name="archive", languages={"SQL": 1}, is_private=False, **common)
    private = SimpleNamespace(name="private-sentinel", languages={}, is_private=True, **common)
    context = (generation, SimpleNamespace(), original, extract_sections(original), [public, private], None)
    monkeypatch.setattr(Orchestrator, "_load_context", AsyncMock(return_value=context))
    monkeypatch.setattr("app.services.pdf_renderer.render_resume_to_pdf", _render_with_fitz)
    llm = SyntheticLLM()
    db = SimpleNamespace(commit=AsyncMock())
    orch = Orchestrator(uuid.uuid4(), llm, db)
    orch.ats_provider = None
    events = [event async for event in orch.run()]
    models = [model for model, _ in llm.calls]
    assert models == [JDRequirements, RepositoryRankings, SkillsDraft, ProjectsDraft]
    assert all("private-sentinel" not in prompt for _, prompt in llm.calls)
    output = next(event["data"] for event in events if event["event"] == "output")
    done = json.loads(next(event["data"] for event in events if event["event"] == "done"))
    assert "SQL" in extract_sections(output)["skills"]
    assert "pandas" not in output.lower()
    assert "Stored audit logs using PostgreSQL." in output
    assert output.endswith("\n\nExperience\nEngineer")
    assert output == generation.rewritten_resume_text == done["rewritten_resume"]
    assert done["ats_score"] == generation.ats_report["score"] == generation.ats_scores[0]
    assert generation.pdf_content is not None
    assert pdf_matches_text(generation.pdf_content, output)
