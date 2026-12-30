"""Threshold and provider routing tests."""

import json
from unittest.mock import AsyncMock

import pytest

from app.schemas.ats import ATSResult
from tests.test_pdf_regen_loop import setup_loop


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("scores", "threshold", "expected_retry", "reason"),
    [
        ([62, 85], 80, [True, False], "threshold_met"),
        ([80], 80, [False], "threshold_met"),
        ([10], 0, [False], "single_pass"),
    ],
)
async def test_injected_provider_thresholds(monkeypatch, scores, threshold, expected_retry, reason):
    orch, generation, provider = setup_loop(monkeypatch, scores)
    events = [event async for event in orch.run_with_ats_loop(threshold, 6)]
    evaluations = [json.loads(e["data"]) for e in events if e["event"] == "ats_evaluation"]
    done = json.loads(next(e["data"] for e in events if e["event"] == "done"))
    assert [item["score"] for item in evaluations] == scores
    assert [item["will_retry"] for item in evaluations] == expected_retry
    assert len(provider.seen) == len(scores)
    assert done["exit_reason"] == reason
    assert done["ats_score"] == generation.ats_report["score"] == max(scores)


@pytest.mark.asyncio
@pytest.mark.parametrize("single_pass", [True, False])
async def test_default_provider_uses_structured_evaluation(monkeypatch, single_pass):
    orch, generation, provider = setup_loop(monkeypatch, [])
    orch.ats_provider = None
    orch._evaluate_ats = AsyncMock(return_value=ATSResult(score=80, details={}))
    events = [event async for event in orch.run_with_ats_loop(0 if single_pass else 80, 5)]
    assert orch._evaluate_ats.await_count == 1
    assert not provider.seen
    done = json.loads(next(e["data"] for e in events if e["event"] == "done"))
    assert done["ats_score"] == generation.ats_report["score"] == 80
