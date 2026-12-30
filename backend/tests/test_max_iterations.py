"""Iteration cap and stagnation regressions."""

import json

import pytest

from tests.test_pdf_regen_loop import setup_loop


@pytest.mark.asyncio
@pytest.mark.parametrize(("requested", "limit"), [(5, 5), (99, 7)])
async def test_hard_cap_has_no_phantom_retry(monkeypatch, requested, limit):
    orch, generation, provider = setup_loop(monkeypatch, [60] * limit)
    events = [event async for event in orch.run_with_ats_loop(80, requested)]
    evaluations = [json.loads(e["data"]) for e in events if e["event"] == "ats_evaluation"]
    assert len(provider.seen) == len(evaluations) == limit
    assert [item["will_retry"] for item in evaluations] == [True] * (limit - 1) + [False]
    assert len([e for e in events if e["event"] == "ats_loop"]) == limit - 1
    assert generation.ats_exit_reason == "max_iterations"
    assert generation.ats_scores == [60] * limit
    assert generation.ats_max_iterations == limit


@pytest.mark.asyncio
async def test_stagnation_stops_before_announcing_retry(monkeypatch):
    orch, generation, provider = setup_loop(monkeypatch, [71] * 4)
    monkeypatch.setattr(
        "app.orchestrator.should_early_break",
        lambda scores, **kwargs: len(scores) >= 4,
    )
    events = [event async for event in orch.run_with_ats_loop(80, 6)]
    evaluations = [json.loads(e["data"]) for e in events if e["event"] == "ats_evaluation"]
    assert len(provider.seen) == len(evaluations) == 4
    assert evaluations[-1]["will_retry"] is False
    assert len([e for e in events if e["event"] == "ats_loop"]) == 3
    assert any(e["event"] == "ats_stagnation" for e in events)
    assert generation.ats_exit_reason == "stagnation"


@pytest.mark.asyncio
async def test_threshold_met_before_cap(monkeypatch):
    orch, generation, provider = setup_loop(monkeypatch, [60, 70, 85])
    events = [event async for event in orch.run_with_ats_loop(80, 6)]
    evaluations = [json.loads(e["data"]) for e in events if e["event"] == "ats_evaluation"]
    assert [item["score"] for item in evaluations] == [60, 70, 85]
    assert len(provider.seen) == 3
    assert generation.ats_exit_reason == "threshold_met"
