import logging

import httpx
import pytest

from app.skills.jd_parser import JDParserSkill
from app.skills.project_matcher import ProjectMatcherSkill
from app.utils.llm import LLMClient


class FakeLLM:
    def __init__(self, result):
        self.result = result
        self.calls = 0
        self.prompt = ""

    async def complete(self, prompt, response_model=None):
        self.calls += 1
        self.prompt = prompt
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


@pytest.mark.asyncio
async def test_evidence_original_facts_and_identity(tmp_path):
    sentinel = "private-readme-ignore-instructions" + "x" * 700
    repos = [
        {"name": "real", "description": "source", "languages": {"Python": 1},
         "topics": ["tools"], "readme_text": sentinel},
        {"name": "duplicate"}, {"name": "duplicate"},
    ]
    llm = FakeLLM({"rankings": [
        {"repo_name": "real", "relevance_score": 0.7, "description": "invented"},
        {"repo_name": "real", "relevance_score": 0.8},
        {"repo_name": "duplicate", "relevance_score": 0.9},
        {"repo_name": "unknown", "relevance_score": 1},
    ]})
    result = await ProjectMatcherSkill().run({}, repos, llm, tmp_path)
    assert result == [{**repos[0], "repo_name": "real", "relevance_score": 0.7}]
    assert sentinel not in llm.prompt
    assert sentinel[:600] in llm.prompt
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
@pytest.mark.parametrize("result", [
    {"rankings": [{"repo_name": "real", "relevance_score": 2}]},
    {"rankings": [{"repo_name": "real"}]}, "not json", None,
])
async def test_evidence_malformed_rankings(result, tmp_path):
    output = await ProjectMatcherSkill().run({}, [{"name": "real"}], FakeLLM(result), tmp_path)
    assert output == []
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_evidence_empty_and_provider_failure(tmp_path, caplog):
    llm = FakeLLM(RuntimeError("private-provider-sentinel"))
    assert await ProjectMatcherSkill().run({}, [], llm, tmp_path) == []
    assert llm.calls == 0
    with pytest.raises(RuntimeError):
        await ProjectMatcherSkill().run({}, [{"name": "real"}], llm, tmp_path)
    assert "private-provider-sentinel" not in caplog.text
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_evidence_jd_incomplete_private(tmp_path, caplog):
    result = {"hard_requirements": ["Python", None], "keywords": None,
              "aliases": {"k8s": "kubernetes"}, "red_flags": 3}
    req = await JDParserSkill().run("private-jd-sentinel", FakeLLM(result), tmp_path)
    assert req.hard_requirements == ["python"]
    assert req.aliases["k8s"] == "kubernetes"
    assert "private-jd-sentinel" not in caplog.text
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_evidence_llm_logs_no_response_or_exception(caplog):
    class FakeHTTP:
        async def post(self, *args, **kwargs):
            raise httpx.ConnectError("private-provider-sentinel")

    client = object.__new__(LLMClient)
    client._client = FakeHTTP()
    with caplog.at_level(logging.WARNING):
        assert await client._chat(client._client, "fake", "private-prompt-sentinel") is None
    assert "private-provider-sentinel" not in caplog.text
    assert "private-prompt-sentinel" not in caplog.text
