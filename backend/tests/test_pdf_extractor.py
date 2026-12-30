import fitz

import app.utils.pdf_draw as pdf_draw
from app.services.pdf_extractor import (
    _extract_section,
    _normalize_header,
    extract_sections,
    extract_text_from_pdf,
    pdf_matches_text,
    replace_sections_in_text,
    rewrite_pdf_layout,
)
from app.services.pdf_renderer import _render_with_fitz, _text_to_html


def test_core_competencies_header():
    """Test that 'Core Competencies' header is recognized and extracted."""
    text = "Core Competencies:\nPython, FastAPI, React\n\nExperience\nSoftware Engineer at Tech Corp"
    sections = extract_sections(text)
    assert isinstance(sections["skills"], str)
    assert "Python" in sections["skills"]
    assert sections["skills"] != ""


def test_technical_skills_colon():
    """Test that 'Technical Skills:' with colon is normalized and extracted."""
    text = "Technical Skills:\n- Python\n- FastAPI\n\nEXPERIENCE\nDeveloper at Startup"
    sections = extract_sections(text)
    assert isinstance(sections["skills"], str)
    assert sections["skills"] != ""
    assert "Python" in sections["skills"]


def test_personal_projects_header():
    """Test that 'Personal Projects' header is recognized."""
    text = "Personal Projects:\n- Web App React/Node\n- Mobile App Flutter\n\nSKILLS\nJavaScript, Python"
    sections = extract_sections(text)
    assert isinstance(sections["projects"], str)
    assert sections["projects"] != ""
    assert "Web App" in sections["projects"]


def test_case_insensitive_and_whitespace():
    """Test that header matching is case-insensitive and handles extra whitespace."""
    text = "  technical   expertise  :\nGo, Rust, TypeScript\n\nProjects\n- Project 1\n- Project 2"
    sections = extract_sections(text)
    assert isinstance(sections["skills"], str)
    assert sections["skills"] != ""
    assert "Go" in sections["skills"]
    assert isinstance(sections["projects"], str)
    assert sections["projects"] != ""


def test_normalize_header():
    """Test header normalization function."""
    assert _normalize_header("Technical Skills:") == "technical skills"
    assert _normalize_header("  Core Competencies  ") == "core competencies"
    assert _normalize_header("Open-Source Projects") == "open-source projects"
    assert _normalize_header("KEY SKILLS") == "key skills"


def test_fallback_when_empty():
    """Keep editable sections empty when no headings are detected."""
    text = "Jane Doe\nSoftware Engineer\n5+ years experience\nPython, FastAPI, React"
    sections = extract_sections(text)
    assert isinstance(sections["skills"], str)
    assert sections["skills"] == ""
    assert sections.get("_fallback") is True
    # Projects should be empty
    assert sections["projects"] == ""


def test_fallback_truncated():
    """Keep long unstructured text out of editable sections."""
    long_text = "A" * 5000  # Create text longer than 4000 chars
    sections = extract_sections(long_text)
    assert isinstance(sections["skills"], str)
    assert sections["skills"] == ""
    assert sections.get("_fallback") is True


def test_extract_section_with_target_names():
    """Test _extract_section function directly with target names."""
    text = "Skills:\nPython, FastAPI\n\nExperience:\nDeveloper at Corp"
    skills = _extract_section(text, {"skills", "technical skills"})
    assert isinstance(skills, str)
    assert "Python" in skills
    assert "Developer at Corp" not in skills  # Should stop at Experience


def test_mixed_headers():
    """Test extraction with mixed header styles."""
    text = """SKILLS
Python, React, Node.js

PROJECTS
- E-commerce platform
- Task management app

EDUCATION
BS Computer Science"""
    sections = extract_sections(text)
    assert isinstance(sections["skills"], str)
    assert sections["skills"] != ""
    assert isinstance(sections["projects"], str)
    assert sections["projects"] != ""
    assert "E-commerce" in sections["projects"]
    assert "Python" in sections["skills"]


def test_no_headers_body_only():
    """Test extraction with no headers - should trigger fallback."""
    text = """Experienced Software Engineer with 8+ years in full-stack development.
Proficient in Python, FastAPI, React, and cloud technologies.
Led development of scalable web applications serving 100K+ users.
Passionate about clean code and system architecture."""
    sections = extract_sections(text)
    assert sections.get("_fallback") is True
    assert isinstance(sections["skills"], str)
    assert sections["skills"] == ""
    assert sections["projects"] == ""


def test_stop_at_next_section():
    """Test that extraction stops at the next section header."""
    text = """Technical Skills:
Python, FastAPI, React

Experience:
Software Engineer at Tech Corp
- Developed web applications"""
    skills = _extract_section(text, {"technical skills", "skills"})
    assert isinstance(skills, str)
    assert "Python" in skills
    assert "Software Engineer at Tech Corp" not in skills  # Should be excluded


def test_empty_languages_still_works():
    """Test that empty languages dict doesn't break extraction."""
    # This is more of an integration test to ensure the service handles edge cases
    text = "Skills:\nPython\n\nProjects:\n- Web App"
    sections = extract_sections(text)
    assert isinstance(sections["skills"], str)
    assert sections["skills"] != ""
    assert isinstance(sections["projects"], str)
    assert sections["projects"] != ""


def test_preserves_other_sections_and_line_endings():
    original = "Jane\r\n## Skills\r\nLanguages: Python\r\n\r\n## Volunteer Work\r\nHelping\r\n"
    result = replace_sections_in_text(original, "C++, C#", "")
    assert result == "Jane\r\n## Skills\r\nC++, C#\r\n\r\n## Volunteer Work\r\nHelping\r\n"
    assert replace_sections_in_text(result, "C++, C#", "") == result
    assert replace_sections_in_text(original, "", "") == original


def test_ambiguous_sections_remain_unchanged():
    original = "Skills\nPython\nTechnical Skills\nRust\n"
    assert replace_sections_in_text(original, "Go", "") == original


def test_supported_missing_section_added_once():
    original = "Jane\nExperience\nEngineer\n"
    result = replace_sections_in_text(original, "Python", "")
    assert replace_sections_in_text(result, "Python", "") == result
    assert result.startswith(original)


def test_pdf_roundtrip_and_agreement():
    text = "Jane\n\n## Skills\nC++, C#\n\n## Experience\nEngineer"
    pdf = _render_with_fitz(text)
    assert pdf_matches_text(pdf, text)
    assert not pdf_matches_text(pdf, text.replace("C++", "C"))
    assert not pdf_matches_text(pdf, text + " extra")


def test_ligatures_preserve_technical_punctuation():
    text = "office efficiency file flow C++ C#"
    pdf = _render_with_fitz(text)
    assert extract_text_from_pdf(pdf) == text
    assert pdf_matches_text(pdf, text)
    assert pdf_matches_text(pdf, "o\ufb00ice e\ufb03ciency \ufb01le \ufb02ow C++ C#")
    assert not pdf_matches_text(pdf, text.replace("C++", "C"))
    assert not pdf_matches_text(pdf, text.replace("C#", "C"))


def test_layout_patch_fails_safely_when_section_missing():
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Jane")
    source = doc.tobytes()
    doc.close()
    assert rewrite_pdf_layout(source, "## Skills\nPython") == b""


def test_renderer_preserves_subheadings_and_surrounding_text():
    result = _text_to_html('Jane\n### Work\n"skills" and "projects"\n## Projects')
    assert "Jane" in result and "Work" in result and "Projects" in result


def test_bold_colon_heading_and_missing_terminal_newline():
    original = "**Skills:**"
    result = replace_sections_in_text(original, "C++, C#", "")
    assert result == "**Skills:**\nC++, C#"
    assert extract_sections(result)["skills"] == "C++, C#"
    assert replace_sections_in_text(result, "C++, C#", "") == result


def test_protected_unmarked_headings():
    for heading in ("Volunteering", "Leadership", "Additional Experience", "Interests", "Honors", "Training"):
        original = f"Skills\nPython\n\n{heading}\nKeep this exact text\n"
        result = replace_sections_in_text(original, "C#", "")
        assert result == f"Skills\nC#\n\n{heading}\nKeep this exact text\n"
        assert extract_sections(original)["skills"] == "Python"


def test_bullet_reading_order_and_technical_punctuation():
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 72), "Skills")
        page.insert_text((72, 90), chr(183))
        page.insert_text((90, 90), "C++ and C#")
        pdf = doc.tobytes()
    assert pdf_matches_text(pdf, "## Skills\n- C++ and C#")
    assert not pdf_matches_text(pdf, "## Skills\n- C and C#")
    assert not pdf_matches_text(pdf, "## Skills\n- C++ and C")


def test_fallback_renders_bullets_and_preserves_neighbors():
    text = "Jane\n\n## Skills\n- C++\n- C#\n\n## Volunteering\nMentor"
    pdf = _render_with_fitz(text)
    assert pdf_matches_text(pdf, text)
    assert not pdf_matches_text(pdf, text.replace("Mentor", ""))


def test_renderer_does_not_treat_hyphenated_text_as_bullet():
    assert "<p>-legacy-tool</p>" in _text_to_html("-legacy-tool")


def test_in_place_rewrite_registers_embedded_fonts(monkeypatch):
    with fitz.open() as doc:
        page = doc.new_page()
        buffer = fitz.Font("helv").buffer
        page.insert_font(fontname="fixturefont", fontbuffer=buffer)
        page.insert_text((72, 50), "Jane", fontname="fixturefont")
        page.insert_text((72, 80), "Skills", fontname="fixturefont")
        page.insert_text((72, 110), "Python and programming technologies", fontname="fixturefont")
        page.insert_text((72, 200), "Experience", fontname="fixturefont")
        page.insert_text((72, 230), "Engineer", fontname="fixturefont")
        original = doc.tobytes()

    registered = []
    register = pdf_draw.register_section_font

    def track_registration(page, style):
        registered.append(style.font)
        return register(page, style)

    monkeypatch.setattr(pdf_draw, "register_section_font", track_registration)
    result = rewrite_pdf_layout(original, "## Skills\n### Tools\nC#")
    assert result
    assert len(registered) >= 2
    assert any(name.startswith("emb_") for name in registered)
    assert pdf_matches_text(result, "Jane\nSkills\nTools\nC#\nExperience\nEngineer")


def test_rendered_pdf_uses_full_text_fallback_when_font_registration_fails(monkeypatch):
    original = "Jane\n\n## Skills\nPython\n\n## Projects\nOld project\n\n## Experience\nEngineer"
    edited = "Jane\n\n## Skills\nC#\n\n## Projects\nOld project\n\n## Experience\nEngineer"
    source = _render_with_fitz(original)
    registrations = []

    def reject_font(page, style):
        registrations.append(style.font)
        return False

    monkeypatch.setattr(pdf_draw, "register_section_font", reject_font)
    result = rewrite_pdf_layout(source, "## Skills\nC#\n\n## Projects\nOld project")
    assert registrations
    assert result == b""
    assert pdf_matches_text(_render_with_fitz(edited), edited)
