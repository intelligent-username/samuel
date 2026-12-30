"""Parser header matrix, fallback-empty, and writer inference tests."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.pdf_extractor import extract_sections, replace_sections_in_text
from app.skills.resume_writer import ResumeWriterSkill

EMPLOYER = "Acme Corp"
DATE_START = "Jun 2023"
DATE_END = "Aug 2023"


def test_tech_stack_header():
    text = "Tech Stack\nPython, SQL, Docker\n\nExperience\nSoftware Engineer at Foo"
    sections = extract_sections(text)
    assert "Python" in str(sections["skills"])
    assert "Software Engineer" not in str(sections["skills"])


def test_stack_colon_header():
    text = "STACK:\nPython, Kubernetes\n\nExperience\nDevOps Engineer"
    sections = extract_sections(text)
    assert "Python" in str(sections["skills"])
    assert "DevOps" not in str(sections["skills"])


def test_expertise_header():
    text = "Expertise\nPython, SQL, ETL\n\nProjects\n- ETL pipeline"
    sections = extract_sections(text)
    assert "Python" in str(sections["skills"])
    assert "ETL pipeline" in str(sections["projects"])


def test_employment_boundary():
    text = "Skills:\nPython, SQL\n\nEmployment\nSoftware Engineer at Acme (2021-2023)"
    sections = extract_sections(text)
    assert "Python" in str(sections["skills"])
    assert "Acme" not in str(sections["skills"])


def test_fallback_empty():
    sections = extract_sections("no headers here")
    assert sections["_fallback"] is True
    assert sections["skills"] == ""
    assert sections["projects"] == ""


def test_replace_sections_no_duplication():
    original = "## Skills\nOld\n\n## Projects\nOldP\n\n## Experience\nWork"
    replaced = replace_sections_in_text(original, "New", "NewP")
    assert replaced.count("## Skills") == 1
    assert "New" in replaced
    again = replace_sections_in_text(replaced, "New", "NewP")
    assert again.count("## Skills") == 1
    assert again.count("## Projects") == 1


@pytest.mark.asyncio
async def test_writer_infers_with_evidence():
    skills_section = "Python, Git"
    projects_section = (
        f"Data Engineering Intern at {EMPLOYER} ({DATE_START} - {DATE_END})\n"
        "- Used Postgres to store audit logs."
    )
    jd_requirements = {
        "keywords": ["python", "sql", "pandas"],
        "hard_requirements": ["sql"],
        "preferred_skills": ["pandas"],
    }
    ranked = [{"name": "audit", "description": "SQL audit logs", "languages": ["SQL"]}]

    async def complete(prompt, response_model):
        evidence = json.loads(prompt.splitlines()[-1])["evidence"]
        if "skill_ids" in response_model.model_fields:
            return response_model(skill_ids=[item["id"] for item in evidence])
        project = evidence[0]
        return response_model(projects=[{
            "project_id": project["id"],
            "bullets": [{"fact_id": project["facts"][0]["id"],
                         "text": "Stored audit logs using PostgreSQL."}],
        }])

    mock_llm = MagicMock()
    mock_llm.complete = AsyncMock(side_effect=complete)
    result = await ResumeWriterSkill().run(
        skills_section=skills_section,
        projects_section=projects_section,
        jd_requirements=jd_requirements,
        ranked_projects=ranked,
        llm=mock_llm,
        debug_dir=None,
    )
    skills_low = result["skills"].lower()
    assert "sql" in skills_low
    assert "pandas" not in skills_low
    assert "python" in skills_low
    assert EMPLOYER in result["projects"]
    assert DATE_START in result["projects"]
    assert DATE_END in result["projects"]
    assert "Stored audit logs using PostgreSQL." in result["projects"]
    assert mock_llm.complete.await_count == 2
