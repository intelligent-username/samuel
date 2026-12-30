"""Unification tests: adapter and orchestrator share one ATS engine."""

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.ats import ATS, ATSContext
from app.orchestrator import build_ats_context
from app.schemas import JDRequirements
from app.services.ats_llm_adapter import ATSLLMAdapter
from app.utils.ats_normalize import normalize_list

STOPWORDS = ["looking", "join", "our", "team"]
ATOMIC_JD = {"keywords": ["python", "kubernetes"], "hard_requirements": ["python"]}


def _atomic_reqs() -> JDRequirements:
    return JDRequirements(
        hard_requirements=["python"],
        preferred_skills=["kubernetes"],
        seniority_level="mid",
        red_flags=[],
        keywords=["python", "kubernetes"],
        experience_requirements=[],
        education_requirements=[],
        aliases={},
    )


def _resume() -> str:
    return (
        "John Doe\njohn@example.com\n+1 555-0100\n"
        "## Skills\nPython, Kubernetes, Docker\n"
        "## Projects\n- Deployed Python service on Kubernetes\n"
        "## Experience\nSoftware Engineer\n"
        "## Education\nBS Computer Science\n"
    )


def _missing_all(details: dict) -> list[str]:
    missing = list(details.get("missing_keywords") or [])
    breakdown = (details.get("breakdown") or {}).get("keyword_coverage") or {}
    missing += list((breakdown.get("details") or {}).get("missing") or [])
    return [str(m).lower() for m in missing]


@pytest.mark.asyncio
async def test_adapter_excludes_stopwords():
    adapter = ATSLLMAdapter()
    resume = "Python developer with Docker experience. " + _resume()
    result = await adapter.evaluate(b"", "looking join our team python", resume)
    missing = _missing_all(result.details or {})
    for stop in STOPWORDS:
        assert stop not in missing
    ctx_keywords = normalize_list(["looking join our team python"])
    assert ctx_keywords == ["python"]


@pytest.mark.asyncio
async def test_adapter_matches_direct_ats_score():
    jd = "Senior Python developer with Kubernetes experience"
    resume = _resume()
    adapter = ATSLLMAdapter()
    adapted = await adapter.evaluate(b"", jd, resume)
    ctx = ATSContext(keywords=normalize_list([jd]), job_description_text=jd)
    direct = ATS().evaluate(resume, ctx)
    assert adapted.score == direct["score"]
    assert (adapted.details or {})["missing_keywords"] == direct["missing_keywords"]


@pytest.mark.asyncio
async def test_orchestrator_evaluate_matches_adapter():
    from app.orchestrator import Orchestrator

    req = _atomic_reqs()
    resume = _resume()
    db = MagicMock()
    db.commit = AsyncMock()
    orch = Orchestrator(uuid.uuid4(), MagicMock(), db, ats_provider=MagicMock())
    first = await orch._evaluate_ats(resume, req, "python kubernetes")
    second = await orch._evaluate_ats(resume, req, "python kubernetes")
    assert first.score == second.score
    adapter = ATSLLMAdapter()
    adapted = await adapter.evaluate(b"", "python kubernetes", resume)
    assert first.score == adapted.score


def test_build_ats_context_atomic_no_stopwords():
    req = _atomic_reqs()
    ctx = build_ats_context(req, "looking join our team python kubernetes")
    assert ctx.keywords == ["python", "kubernetes"]
    for stop in STOPWORDS:
        assert stop not in [k.lower() for k in ctx.keywords]
    assert ATOMIC_JD["keywords"] == ctx.keywords[:2]


def test_empty_targets_have_no_keyword_coverage_and_warn():
    report = ATS().evaluate(_resume(), ATSContext())
    coverage = report["breakdown"]["keyword_coverage"]
    assert coverage["score"] == 0
    assert coverage["warnings"]
    assert not coverage["passed"]


def test_preferred_only_targets_are_scored():
    context = ATSContext(preferred_skills=["kubernetes"])
    matched = ATS().evaluate(_resume(), context)
    missing = ATS().evaluate(_resume().replace("Kubernetes", "Terraform"), context)
    assert matched["score"] > missing["score"]
    assert "kubernetes" in [item.lower() for item in missing["missing_keywords"]]


def test_mixed_target_lists_merge_and_deduplicate_aliases():
    context = ATSContext(
        keywords=["python", "k8s"],
        hard_requirements=["Python", "PostgreSQL"],
        preferred_skills=["kubernetes", "docker"],
    )
    report = ATS().evaluate(_resume(), context)
    coverage = report["breakdown"]["keyword_coverage"]
    assert coverage["details"]["total_count"] == 4
    assert any("postgresql" in issue.lower() for issue in coverage["issues"])
    assert any("postgresql" in item.lower() for item in report["missing_keywords"])


@pytest.mark.asyncio
async def test_raw_and_equivalent_structured_targets_have_equal_results():
    resume = _resume()
    raw = "Python, Kubernetes, Docker"
    adapted = await ATSLLMAdapter().evaluate(b"", raw, resume)
    direct = ATS().evaluate(
        resume,
        ATSContext(hard_requirements=["python", "kubernetes", "docker"]),
    )
    assert adapted.score == direct["score"]
    assert (adapted.details or {})["missing_keywords"] == direct["missing_keywords"]
    assert (adapted.details or {})["breakdown"]["keyword_coverage"]["score"] == (
        direct["breakdown"]["keyword_coverage"]["score"]
    )


def test_relevant_edits_improve_score_without_repetition_or_unrelated_credit():
    context = ATSContext(hard_requirements=["python", "kubernetes", "postgresql"])
    base = _resume().replace("Kubernetes", "Terraform")
    added = base.replace("Python, Terraform, Docker", "Python, Kubernetes, Docker")
    removed = base.replace("Python", "Ruby")
    repeated = base.replace("Python, Terraform, Docker", "Python, Python, Docker")
    unrelated = base.replace("Terraform", "Ansible")
    engine = ATS()
    baseline_score = engine.evaluate(base, context)["score"]
    assert engine.evaluate(added, context)["score"] > baseline_score
    assert engine.evaluate(removed, context)["score"] < baseline_score
    assert engine.evaluate(repeated, context)["score"] == baseline_score
    assert engine.evaluate(unrelated, context)["score"] == baseline_score
