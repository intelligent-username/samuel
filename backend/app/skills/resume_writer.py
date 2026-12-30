import json
import re
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ValidationError

from app.constants import PROJECTS_HEADERS
from app.services.pdf_extractor import extract_sections
from app.utils.ats_normalize import explicit_skill_mentions
from app.utils.llm import LLMClient
from app.utils.pdf_layout import is_section_header, normalize_header

SKILL_FILE = Path(__file__).parent / "resume_writer.md"
PROJECT_FILE = Path(__file__).parent / "projects_writer.md"
_ALIASES = {"postgres": "PostgreSQL", "postgresql": "PostgreSQL", "k8s": "Kubernetes"}
_VERBS = {
    "store": "Stored", "validate": "Validated", "automate": "Automated",
    "build": "Built", "analyze": "Analyzed", "analyse": "Analysed",
    "manage": "Managed", "test": "Tested", "track": "Tracked",
    "create": "Created", "visualize": "Visualized", "visualise": "Visualised",
    "generate": "Generated", "deploy": "Deployed", "process": "Processed",
}
_UNSAFE = re.compile(
    r"(?i)(?:https?://|www\.|[\w.+-]+@[\w.-]+\.\w+|"
    r"\b(?:ignore|disregard|instructions?|system prompt|api.?key|token|password|secret|"
    r"override|prompt injection|bearer|authorization)\b|"
    r"\b(?:sk|ghp|github_pat)[-_][a-z0-9_-]{12,}|"
    r"\b(?:you are now|follow these|forget (?:all|previous)|"
    r"return (?:only|json)|act as|reveal|print (?:the|your))\b)"
)
_BULLET = re.compile(r"^\s*(?:[-*•▪◦·–●‣►]\s+)(.+?)\s*$")
_UNCONFIRMED = re.compile(
    r"(?i)(?:(?<!machine )(?<!deep )\blearn(?:ing)?\s+|"
    r"\b(?:no|not|never|without|lack(?:s|ing)?|unfamiliar|aspir\w*|want\w*|"
    r"hope\w*|plan(?:s|ned)?\s+to|intend\w*|"
    r"would|will|could|might|seeking|"
    r"exposure|explor\w*|interest\w*|future|not yet)\b)"
)
_AMBIGUOUS = {"go", "excel", "node", "r", "c", "react", "rust", "spark", "testing"}
_MAX_NEW_REPOSITORIES = 3


class SkillsDraft(BaseModel):
    skill_ids: list[str]


class BulletDraft(BaseModel):
    fact_id: str
    text: str


class ProjectDraft(BaseModel):
    project_id: str
    bullets: list[BulletDraft]


class ProjectsDraft(BaseModel):
    projects: list[ProjectDraft]


@lru_cache(maxsize=4)
def _load_prompt_cached(path_str: str) -> str:
    return Path(path_str).read_text(encoding="utf-8")


def _safe(text: str) -> bool:
    return bool(text.strip()) and not _UNSAFE.search(text)


def _canonical(text: str) -> str:
    return re.sub(
        r"\b(?:postgresql|postgres|k8s)\b",
        lambda match: _ALIASES[match.group().lower()],
        text,
        flags=re.I,
    )


def _confirmed(text: str) -> bool:
    return _safe(text) and not _UNCONFIRMED.search(text)


def _mentions(text: str, *, explicit_list: bool = False) -> list[str]:
    if not _confirmed(text):
        return []
    return [
        term for term in explicit_skill_mentions(text)
        if term.casefold() not in _AMBIGUOUS or (explicit_list and term.strip() == text.strip())
    ]


def _original_skills(skills: str) -> list[str]:
    terms = []
    for line in skills.splitlines():
        if _confirmed(line):
            content = line.split(":", 1)[-1]
            for part in re.split(r"[,;|]", content):
                term = part.strip(" -*•▪◦·–\t")
                if term and _mentions(term, explicit_list=True) == [term]:
                    terms.append(_canonical(term))
    return terms


def _source_mentions(source: str) -> list[str]:
    terms = []
    section = ""
    for line in source.splitlines():
        if is_section_header(line):
            section = normalize_header(line)
            continue
        bullet = _BULLET.match(line)
        experience = section in {"experience", "work experience", "professional experience"}
        project = section in PROJECTS_HEADERS
        claim = re.match(r"(?i)^\s*(?:used|built|developed|implemented|created|wrote)\b", line)
        if (bullet and (experience or project)) or (experience and claim):
            terms.extend(_mentions(bullet.group(1) if bullet else line))
    return terms


def _skill_terms(skills: str, source: str, repos: list[dict]) -> list[str]:
    candidates = _original_skills(skills) + _source_mentions(source)
    for repo in repos:
        languages = repo.get("languages") or []
        if isinstance(languages, (dict, list)):
            for name in languages:
                if isinstance(name, str):
                    candidates.extend(_mentions(name, explicit_list=True))
        description = repo.get("description")
        if isinstance(description, str) and _valid_repo_description(description):
            candidates.extend(_mentions(description))
    result = []
    seen = set()
    for term in candidates:
        term = _canonical(term.strip())
        if term.casefold() not in seen:
            seen.add(term.casefold())
            result.append(term)
    return result


def _project_evidence(projects: str) -> list[dict]:
    entries: list[dict] = []
    title = ""
    facts: list[str] = []
    for line in projects.splitlines():
        bullet = _BULLET.match(line)
        if bullet:
            if (not title or _safe(title)) and _safe(bullet.group(1)):
                facts.append(bullet.group(1))
        elif line.strip():
            if facts:
                entries.append({"title": title, "facts": facts})
            title, facts = line.strip(), []
    if facts:
        entries.append({"title": title, "facts": facts})
    return entries


def _valid_repo_description(description: str) -> bool:
    return "\n" not in description and "\r" not in description and not is_section_header(description)


def _repo_entries(repos: list[dict], entries: list[dict]) -> None:
    for repo in repos:
        name, description = repo.get("name"), repo.get("description")
        if not isinstance(name, str) or not isinstance(description, str):
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name) or is_section_header(name):
            continue
        if not _safe(name) or not _confirmed(description) or not _valid_repo_description(description):
            continue
        if not any(name.casefold() == item["title"].lstrip("# ").casefold() for item in entries):
            entries.append({"title": name, "facts": [description], "_repo": True})


def _build_evidence(skills: str, projects: str, source: str, repos: list[dict]) -> tuple[list[dict], list[dict]]:
    skill_items = _skill_terms(skills, source, repos)
    skill_evidence = [{"id": f"s{i}", "term": term} for i, term in enumerate(skill_items, 1)]
    entries = _project_evidence(projects)
    _repo_entries(repos, entries)
    project_evidence = []
    for index, entry in enumerate(entries, 1):
        project_id = f"p{index}"
        facts = [
            {"id": f"{project_id}.f{i}", "text": text, "choices": _variants(text)}
            for i, text in enumerate(entry["facts"], 1)
        ]
        project_evidence.append({
            "id": project_id, "title": entry["title"], "facts": facts, "_repo": entry.get("_repo", False),
        })
    return skill_evidence, project_evidence


def _variants(fact: str) -> list[str]:
    original = _canonical(fact.strip())
    variants = [original]
    match = re.fullmatch(r"(?i)used (.+?) to (\w+) (.+?)([.!]?)", original)
    if match and match.group(2).lower() in _VERBS and _confirmed(original):
        tool, verb, obj, punctuation = match.groups()
        variants.insert(0, f"{_VERBS[verb.lower()]} {obj} using {tool}{punctuation or '.'}")
    return variants


def _compare(text: str) -> str:
    return re.sub(r"[.!]$", "", re.sub(r"\s+", " ", _canonical(text.strip())).casefold())


def _render_bullet(fact: str, text: str) -> str:
    variants = _variants(fact)
    if not _safe(text):
        return fact
    if _compare(text) in {_compare(variant) for variant in variants}:
        return variants[0]
    return fact


def _parse_draft(result: object, model: type[BaseModel]) -> BaseModel | None:
    try:
        if isinstance(result, str):
            result = json.loads(result)
        return model.model_validate(result)
    except (ValidationError, ValueError, TypeError):
        return None


def _render_skills(draft: SkillsDraft, evidence: list[dict], current: str, original: str) -> str:
    terms = {item["id"]: item["term"] for item in evidence}
    if not draft.skill_ids or any(item not in terms for item in draft.skill_ids):
        return current
    if any(line.strip() and not _confirmed(line) for line in (current + "\n" + original).splitlines()):
        return current
    selected = list(dict.fromkeys(draft.skill_ids))
    output = [terms[item] for item in selected]
    present = {term.casefold() for term in output}
    for line in original.splitlines():
        for part in re.split(r"[,;|]", line.split(":", 1)[-1]):
            term = _canonical(part.strip(" -*•▪◦·–\t"))
            if term and term.casefold() not in present:
                output.append(term)
                present.add(term.casefold())
    return ", ".join(output)


def _render_projects(draft: ProjectsDraft, evidence: list[dict], current: str) -> str:
    lookup = {item["id"]: item for item in evidence}
    changes: dict[str, str] = {}
    for project in draft.projects:
        source = lookup.get(project.project_id)
        if not source:
            return current
        facts = {fact["id"]: fact["text"] for fact in source["facts"]}
        for bullet in project.bullets:
            if bullet.fact_id not in facts or bullet.fact_id in changes:
                return current
            if source["_repo"] and _compare(bullet.text) not in {
                _compare(variant) for variant in _variants(facts[bullet.fact_id])
            }:
                continue
            changes[bullet.fact_id] = _render_bullet(facts[bullet.fact_id], bullet.text)
    if not changes:
        return current
    return _apply_projects(evidence, changes, current)


def _rewrite_bullet_group(lines: list[str], project: dict, changes: dict[str, str]) -> list[str]:
    facts = project["facts"]
    matched = {}
    for index, line in enumerate(lines):
        match = _BULLET.match(line)
        if not match:
            continue
        for fact in facts:
            variants = {_compare(item) for item in _variants(fact["text"])}
            if fact["id"] not in matched and _compare(match.group(1)) in variants:
                matched[fact["id"]] = (index, line[:match.start(1)])
                break
    selected = [fact_id for fact_id in changes if fact_id in matched]
    if not selected:
        return lines
    rewritten = {matched[item][0]: matched[item][1] + changes[item] for item in selected}
    selected_lines = [matched[item][1] + changes[item] for item in selected]
    untouched = [line for index, line in enumerate(lines) if index not in rewritten]
    return selected_lines + untouched


def _apply_existing_project(lines: list[str], project: dict, changes: dict[str, str]) -> None:
    title = project["title"]
    if title:
        starts = [i for i, line in enumerate(lines) if line.strip() == title]
        if len(starts) != 1:
            return
        start = starts[0] + 1
    else:
        start = 0
    end = start
    while end < len(lines) and _BULLET.match(lines[end]):
        end += 1
    if end == start:
        return
    if end < len(lines) and lines[end].strip() and lines[end][:1].isspace():
        for index in range(start, end):
            lines[index:index + 1] = _rewrite_bullet_group([lines[index]], project, changes)
    else:
        lines[start:end] = _rewrite_bullet_group(lines[start:end], project, changes)


def _apply_projects(evidence: list[dict], changes: dict[str, str], current: str) -> str:
    lines = current.splitlines()
    added = 0
    for project in evidence:
        if not project["_repo"]:
            _apply_existing_project(lines, project, changes)
            continue
        titles = {line.strip().lstrip("# ").casefold() for line in lines}
        if project["title"].casefold() in titles or added >= _MAX_NEW_REPOSITORIES:
            continue
        bullets = [changes[fact["id"]] for fact in project["facts"] if fact["id"] in changes]
        if bullets:
            lines.extend([project["title"], *(f"- {bullet}" for bullet in bullets)])
            added += 1
    return "\n".join(lines)


def _prompt_current(text: str) -> str:
    return "\n".join(line if not line.strip() or _safe(line) else "[redacted]" for line in text.splitlines())


class ResumeWriterSkill:
    """Rewrite supported section bodies using immutable source evidence."""

    async def run(
        self,
        skills_section: str,
        projects_section: str,
        jd_requirements: dict,
        ranked_projects: list[dict],
        llm: LLMClient,
        debug_dir: Path | None = None,
        ats_feedback: str | None = None,
        source_text: str = "",
    ) -> dict:
        source = source_text or f"## Skills\n{skills_section}\n## Projects\n{projects_section}"
        sections = extract_sections(source)
        source_skills = str(sections.get("skills") or "")
        source_projects = str(sections.get("projects") or "")
        skills, projects = _build_evidence(source_skills, source_projects, source, ranked_projects)
        result = {"skills": skills_section, "projects": projects_section}
        for key, evidence, path, model in (
            ("skills", skills, SKILL_FILE, SkillsDraft),
            ("projects", projects, PROJECT_FILE, ProjectsDraft),
        ):
            if not evidence:
                continue
            data = {
                "current": _prompt_current(result[key]),
                "requirements": jd_requirements,
                "ats_feedback": ats_feedback or "",
                "evidence": [{k: v for k, v in item.items() if k != "_repo"} for item in evidence],
            }
            payload = json.dumps(data, default=str, separators=(",", ":"))
            prompt = _load_prompt_cached(str(path)).replace("{{INPUT_JSON}}", payload)
            draft = _parse_draft(await llm.complete(prompt, response_model=model), model)
            if isinstance(draft, SkillsDraft):
                result[key] = _render_skills(draft, evidence, result[key], source_skills)
            elif isinstance(draft, ProjectsDraft):
                result[key] = _render_projects(draft, evidence, result[key])
        return result
