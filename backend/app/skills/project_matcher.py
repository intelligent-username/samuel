import json
import logging
from collections import Counter
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from app.utils.llm import LLMClient, extract_json

logger = logging.getLogger(__name__)
SKILL_FILE = Path(__file__).parent / "project_matcher.md"


@lru_cache(maxsize=4)
def _load_prompt_cached(path_str: str) -> str:
    return Path(path_str).read_text(encoding="utf-8")


class RankedRepo(BaseModel):
    repo_name: str
    relevance_score: float = Field(ge=0, le=1, allow_inf_nan=False)


class RepositoryRankings(BaseModel):
    rankings: list[RankedRepo]


def _verified_rankings(result: object, repos: list[dict]) -> list[dict]:
    if isinstance(result, str):
        result = extract_json(result)
    try:
        rankings = result if isinstance(result, RepositoryRankings) else RepositoryRankings.model_validate(result)
    except ValidationError:
        logger.warning("Project matcher response failed validation")
        return []
    counts = Counter(r.get("name") for r in repos if isinstance(r.get("name"), str))
    sources = {r["name"]: r for r in repos if isinstance(r.get("name"), str) and counts[r["name"]] == 1}
    seen: set[str] = set()
    verified = []
    for rank in rankings.rankings:
        if rank.repo_name not in sources or rank.repo_name in seen:
            continue
        seen.add(rank.repo_name)
        source = sources[rank.repo_name]
        facts = {key: source.get(key) for key in ("name", "description", "languages", "topics", "readme_text")}
        verified.append(facts | {"repo_name": rank.repo_name, "relevance_score": rank.relevance_score})
    return sorted(verified, key=lambda item: item["relevance_score"], reverse=True)


def _ranking_view(repo: dict) -> dict:
    languages = repo.get("languages") or {}
    topics = repo.get("topics") or []
    return {
        "name": repo.get("name"),
        "description": str(repo.get("description") or "")[:500],
        "languages": [str(name)[:100] for name in list(languages)[:30]],
        "topics": [str(topic)[:100] for topic in topics[:30]],
        "readme_text": str(repo.get("readme_text") or "")[:600],
    }


class ProjectMatcherSkill:
    """Rank repositories while retaining only original source facts."""

    async def run(
        self,
        jd_requirements: dict,
        repos: list[dict],
        llm: LLMClient,
        debug_dir: Path | None = None,
    ) -> list[dict]:
        if not repos:
            return []
        data = json.dumps({
            "requirements": jd_requirements,
            "repositories": [_ranking_view(repo) for repo in repos],
        }, default=str)
        prompt = _load_prompt_cached(str(SKILL_FILE)).replace("{{INPUT_JSON}}", data)
        result = await llm.complete(prompt, response_model=RepositoryRankings)
        return _verified_rankings(result, repos)
