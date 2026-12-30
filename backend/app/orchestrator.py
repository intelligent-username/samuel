import asyncio
import json
import logging
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.ats import ATS, ATSContext
from app.config import settings
from app.constants import ATS_MAX_ITERATIONS_CAP, ATS_MIN_ITERATIONS
from app.models.generation import Generation
from app.models.repository import Repository
from app.models.user import User
from app.schemas.ats import ATSResult
from app.services.ats_base import ATEvaluationError, ATSProvider
from app.services.ats_llm_adapter import ATSLLMAdapter
from app.services.ats_stagnation import should_early_break
from app.services.pdf_extractor import extract_sections, pdf_matches_text, replace_sections_in_text, rewrite_pdf_layout
from app.skills.jd_parser import JDParserSkill
from app.skills.project_matcher import ProjectMatcherSkill
from app.skills.resume_writer import ResumeWriterSkill
from app.utils.ats_normalize import normalize_list
from app.utils.llm import LLMClient

logger = logging.getLogger(__name__)


def _as_str_list(value: object) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(v).strip() for v in value if str(v).strip()]


def build_ats_context(jd_requirements: object, jd_text: str = "") -> ATSContext:
    if jd_requirements is None:
        return ATSContext(job_description_text=str(jd_text or ""))
    if isinstance(jd_requirements, dict):
        keywords = normalize_list(_as_str_list(jd_requirements.get("keywords")))
        hard = normalize_list(_as_str_list(jd_requirements.get("hard_requirements")))
        preferred = normalize_list(_as_str_list(jd_requirements.get("preferred_skills")))
        text = str(jd_requirements.get("job_description_text") or jd_text or "")
    else:
        keywords = normalize_list(_as_str_list(getattr(jd_requirements, "keywords", [])))
        hard = normalize_list(_as_str_list(getattr(jd_requirements, "hard_requirements", [])))
        preferred = normalize_list(_as_str_list(getattr(jd_requirements, "preferred_skills", [])))
        text = str(getattr(jd_requirements, "job_description_text", "") or jd_text or "")
    return ATSContext(
        keywords=keywords, hard_requirements=hard, preferred_skills=preferred, job_description_text=text,
    )


def _report_to_result(report: dict) -> ATSResult:
    score = max(0, min(100, int(report.get("score", 0))))
    details = {
        "issues": report.get("issues", []),
        "warnings": report.get("warnings", []),
        "missing_keywords": report.get("missing_keywords", []),
        "breakdown": report.get("breakdown", {}),
    }
    return ATSResult(score=score, details=details, raw_report=json.dumps(report))


def _loop_feedback(details: dict | None) -> tuple[list, list[str]]:
    if not details:
        return [], []
    missing = details.get("missing_keywords") or []
    if not missing:
        breakdown = details.get("breakdown") or {}
        kw = breakdown.get("keyword_coverage") or {}
        missing = (kw.get("details") or {}).get("missing") or []
    warnings = details.get("warnings") or []
    issues = details.get("issues") or []
    merged = list(warnings) + [w for w in issues if w not in warnings]
    return list(missing), merged


@dataclass
class _Attempt:
    skills: str
    projects: str
    text: str
    pdf: bytes | None
    result: ATSResult


def _feedback(best: _Attempt | None, threshold: int) -> str:
    if best is None:
        return "Use only supported evidence; improve section clarity."
    missing, warnings = _loop_feedback(best.result.details)
    gaps = ", ".join(str(item)[:100] for item in missing[:10]) or "none"
    issues = "; ".join(str(item)[:200] for item in warnings[:5]) or "none"
    return (
        f"ATS score {best.result.score}/{threshold}; missing keywords: {gaps}; "
        f"issues: {issues}. Use only supported evidence; do not invent missing skills."
    )


def _event(name: str, payload: dict) -> dict:
    return {"event": name, "data": json.dumps(payload)}


class Orchestrator:
    """Master agent that calls skills in sequence and yields SSE events in real time."""

    def __init__(
        self, generation_id: uuid.UUID, llm: LLMClient, db: AsyncSession, ats_provider: ATSProvider | None = None
    ):
        self.generation_id = generation_id
        self.llm = llm
        self.db = db
        if ats_provider is not None:
            self.ats_provider = ats_provider
        else:
            try:
                from app.services.ats_registry import registry

                self.ats_provider = registry.get_default()
            except Exception:
                self.ats_provider = None  # type: ignore[assignment]

    async def _evaluate_ats(self, resume_text: str, jd_requirements: object, jd_text: str = "") -> ATSResult:
        try:
            ctx = build_ats_context(jd_requirements, jd_text)
            if not resume_text or not resume_text.strip():
                return ATSResult(score=0, details={"error": "empty input"}, raw_report=None)
            return _report_to_result(ATS().evaluate(resume_text, ctx))
        except ATEvaluationError:
            logger.warning("ATS eval failed: %s", "ATEvaluationError")
            return ATSResult(score=0, details={"error": "evaluation failed"}, raw_report=None)
        except Exception as e:
            logger.warning("ATS eval unexpected: %s", type(e).__name__)
            return ATSResult(score=0, details={"error": "evaluation failed"}, raw_report=None)

    async def _evaluate_attempt(
        self, pdf_bytes: bytes | None, full_text: str, jd_requirements: object, jd_text: str
    ) -> ATSResult:
        if self.ats_provider is None or isinstance(self.ats_provider, ATSLLMAdapter):
            return await self._evaluate_ats(full_text, jd_requirements, jd_text)
        try:
            return await self.ats_provider.evaluate(pdf_bytes or b"", jd_text, resume_text=full_text)
        except ATEvaluationError:
            logger.warning("ATS eval failed: ATEvaluationError")
            return ATSResult(score=0, details={"error": "evaluation failed"}, raw_report=None)

    async def _load_context(self) -> tuple:
        """Load generation, user, resume sections, repos, original PDF."""
        generation = await self._get_generation()
        result = await self.db.execute(select(User).where(User.id == generation.user_id))
        user = result.scalar_one_or_none()
        if not user:
            raise ValueError("User not found")
        original_text = generation.resume.extracted_text if generation.resume else ""
        sections = extract_sections(original_text)
        repos, original_pdf = await asyncio.gather(
            self._get_repos(user),
            self._load_original_pdf(generation),
        )
        return generation, user, original_text, sections, repos, original_pdf

    async def _load_original_pdf(self, generation: Generation) -> bytes | None:
        if generation.resume and generation.resume.pdf_content:
            return generation.resume.pdf_content
        return None

    async def _run_steps_1_3(
        self, generation: Generation, repos: list, sections: dict, out: dict, source_text: str | None = None
    ) -> AsyncGenerator[dict, None]:
        """Yield jd_parser, project_matcher, resume_writer events. Store results in out."""
        yield _event("step-start", {"step": "jd_parser", "message": "Analyzing job description requirements..."})
        jd_requirements = await JDParserSkill().run(generation.job_description_text, self.llm)
        num_keywords = len(getattr(jd_requirements, "keywords", []) or [])
        yield _event("step-done", {
            "step": "jd_parser", "summary": f"Identified {num_keywords} key skills/requirements",
        })
        yield _event("step-start", {
            "step": "project_matcher", "message": "Matching repositories against requirements...",
        })
        repo_dicts = [
            {"name": r.name, "description": r.description, "stars": r.stars, "languages": r.languages,
             "topics": r.topics, "readme_text": r.readme_text}
            for r in repos if not r.is_private
        ][:30]
        jd_req_dict = jd_requirements.model_dump()
        ranked_projects = await ProjectMatcherSkill().run(jd_req_dict, repo_dicts, self.llm)
        yield _event("step-done", {
            "step": "project_matcher", "summary": f"Ranked {len(ranked_projects)} matching projects",
        })
        yield _event("step-start", {"step": "resume_writer", "message": "Rewriting Skills and Projects sections..."})
        writer = ResumeWriterSkill()
        skills_raw = str(sections.get("skills") or "")
        projects_raw = str(sections.get("projects") or "")
        if source_text is None:
            source_text = generation.resume.extracted_text if generation.resume else ""
        rewritten = await writer.run(
            skills_section=skills_raw, projects_section=projects_raw, jd_requirements=jd_req_dict,
            ranked_projects=ranked_projects, llm=self.llm, source_text=source_text,
        )
        new_skills = rewritten.get("skills", "").strip()
        new_projects = rewritten.get("projects", "").strip()
        full_text = replace_sections_in_text(source_text, new_skills, new_projects)
        summary = (
            "Skills and Projects updated" if new_skills != skills_raw or new_projects != projects_raw
            else "No supported section changes"
        )
        yield _event("step-done", {"step": "resume_writer", "summary": summary})
        out.update({
            "jd_requirements": jd_requirements, "jd_req_dict": jd_req_dict, "ranked_projects": ranked_projects,
            "writer": writer, "new_skills": new_skills, "new_projects": new_projects, "full_rewritten_text": full_text,
        })

    async def _render_pdf_bytes(
        self, original_pdf: bytes | None, new_skills: str, new_projects: str, full_text: str
    ) -> bytes | None:
        """Rewrite original PDF in place, else render from text."""
        if original_pdf:
            try:
                rewritten_md = "\n\n".join(
                    f"## {title}\n{body}"
                    for title, body in (("Skills", new_skills), ("Projects", new_projects))
                    if body.strip()
                )
                rendered = await asyncio.to_thread(rewrite_pdf_layout, original_pdf, rewritten_md)
                if rendered and await asyncio.to_thread(pdf_matches_text, rendered, full_text):
                    return rendered
            except Exception as e:
                logger.warning("In-place PDF rewrite failed: %s", type(e).__name__)
        try:
            from app.services.pdf_renderer import render_resume_to_pdf

            rendered = await asyncio.to_thread(render_resume_to_pdf, full_text)
            if rendered and await asyncio.to_thread(pdf_matches_text, rendered, full_text):
                return rendered
        except Exception as e:
            logger.warning("PDF render failed: %s", type(e).__name__)
        return None

    async def run(self) -> AsyncGenerator[dict, None]:
        async for event in self.run_with_ats_loop():
            yield event

    async def _rewrite_attempt(
        self, out: dict, best: _Attempt | None, original_text: str, threshold: int
    ) -> tuple[str, str]:
        skills = best.skills if best else out["new_skills"]
        projects = best.projects if best else out["new_projects"]
        rewritten = await out["writer"].run(
            skills_section=skills, projects_section=projects, jd_requirements=out["jd_req_dict"],
            ranked_projects=out["ranked_projects"], llm=self.llm,
            source_text=original_text, ats_feedback=_feedback(best, threshold),
        )
        return rewritten.get("skills", "").strip() or skills, rewritten.get("projects", "").strip() or projects

    async def _score_attempt(
        self, generation: Generation, out: dict, original_pdf: bytes | None,
        skills: str, projects: str, text: str,
    ) -> _Attempt:
        pdf = await self._render_pdf_bytes(original_pdf, skills, projects, text)
        result = await self._evaluate_attempt(pdf, text, out["jd_requirements"], generation.job_description_text)
        return _Attempt(skills, projects, text, pdf, result)

    async def _finish(
        self, generation: Generation, best: _Attempt, scores: list[int], reason: str
    ) -> dict:
        iterations = [{"iteration": index, "score": score} for index, score in enumerate(scores, 1)]
        generation.rewritten_resume_text = best.text
        generation.pdf_content = best.pdf
        generation.ats_report = {
            "score": best.result.score, "details": best.result.details, "raw_report": best.result.raw_report,
        }
        generation.ats_scores = scores
        generation.iterations = iterations
        generation.ats_exit_reason = reason
        generation.status = "completed"
        generation.completed_at = datetime.now(timezone.utc)
        await self.db.commit()
        return _event("done", {
            "generation_id": str(self.generation_id), "ats_score": best.result.score, "ats_scores": scores,
            "exit_reason": reason, "iterations": iterations, "rewritten_resume": best.text,
            "pdf_url": f"/generate/{self.generation_id}/download",
        })

    async def run_with_ats_loop(
        self, ats_threshold: int | None = None, ats_max_iterations: int | None = None,
    ) -> AsyncGenerator[dict, None]:
        generation, _, original_text, sections, repos, original_pdf = await self._load_context()
        if sections.get("_fallback"):
            yield _event("warning", {"message": "No editable headings detected. Only supported sections can be added."})
        single_pass = ats_threshold is None or ats_threshold == 0
        threshold = ats_threshold or 0
        requested = ats_max_iterations if ats_max_iterations is not None else settings.ats_max_iterations
        max_iter = 1 if single_pass else max(ATS_MIN_ITERATIONS, min(ATS_MAX_ITERATIONS_CAP, int(requested)))
        generation.status = "running"
        generation.ats_threshold = ats_threshold
        generation.ats_max_iterations = (ats_max_iterations or settings.ats_max_iterations) if single_pass else max_iter
        await self.db.commit()
        out: dict = {}
        async for event in self._run_steps_1_3(generation, repos, sections, out, source_text=original_text):
            yield event
        skills, projects = out["new_skills"], out["new_projects"]
        text = out["full_rewritten_text"]
        scores: list[int] = []
        best: _Attempt | None = None
        reason = "single_pass" if single_pass else "max_iterations"
        for iteration in range(1, max_iter + 1):
            if iteration > 1:
                yield _event("ats_loop", {"iteration": iteration, "score": scores[-1], "threshold": ats_threshold})
                yield _event("step-start", {
                    "step": "resume_writer", "message": f"Refining resume (iteration {iteration}/{max_iter})...",
                })
                skills, projects = await self._rewrite_attempt(out, best, original_text, threshold)
                text = replace_sections_in_text(original_text, skills, projects)
                yield _event("step-done", {
                    "step": "resume_writer", "summary": f"Refined Skills/Projects (iteration {iteration})",
                })
            yield _event("step-start", {
                "step": "ats_checker", "message": "Running deterministic ATS compatibility audit...",
            })
            attempt = await self._score_attempt(generation, out, original_pdf, skills, projects, text)
            scores.append(attempt.result.score)
            valid = not (attempt.result.details and "error" in attempt.result.details)
            if valid and (best is None or attempt.result.score > best.result.score):
                best = attempt
            yield _event("step-done", {"step": "ats_checker", "summary": f"ATS Score: {scores[-1]}/100"})
            met = not single_pass and valid and attempt.result.score >= threshold
            stagnant = (
                not single_pass and not met and iteration < max_iter
                and should_early_break(
                    scores, window=settings.ats_stagnation_window, min_relative_gain=settings.ats_min_gain,
                )
            )
            retry = not single_pass and not met and not stagnant and iteration < max_iter
            yield _event("ats_evaluation", {
                "score": scores[-1], "threshold": ats_threshold, "will_retry": retry, "iteration": iteration,
            })
            if met:
                reason = "threshold_met"
                break
            if stagnant:
                reason = "stagnation"
                yield _event("ats_stagnation", {
                    "window": settings.ats_stagnation_window, "min_gain": settings.ats_min_gain,
                    "scores_slice": scores[-(settings.ats_stagnation_window + 1):],
                })
                break
        if best is None:
            raise RuntimeError("ATS evaluation failed")
        done = await self._finish(generation, best, scores, reason)
        yield {"event": "output", "data": best.text}
        yield done

    async def _get_generation(self) -> Generation:
        result = await self.db.execute(
            select(Generation)
            .where(Generation.id == self.generation_id)
            .options(selectinload(Generation.resume))
        )
        gen = result.scalar_one_or_none()
        if not gen:
            raise ValueError("Generation not found")
        return gen

    async def _get_repos(self, user: User) -> list[Repository]:
        result = await self.db.execute(
            select(Repository).where(Repository.user_id == user.id).order_by(Repository.stars.desc())
        )
        return list(result.scalars().all())
