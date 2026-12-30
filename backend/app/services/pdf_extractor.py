import asyncio
import re

import fitz  # PyMuPDF

from app.constants import PROJECTS_HEADERS, SKILLS_HEADERS
from app.utils.pdf_layout import (
    collect_ruling_lines,
    insert_section_text,
    is_section_header,
    normalize_header,
    profile_section,
    restore_ruling_lines,
)

_normalize_header = normalize_header

_LATIN_LIGATURES = str.maketrans({
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\ufb05": "st",
    "\ufb06": "st",
})


def extract_text_from_pdf(content: bytes) -> str:
    """Extract all text from a PDF document."""
    return _extract_text_from_pdf_sync(content)


def _extract_text_from_pdf_sync(content: bytes) -> str:
    with fitz.open(stream=content, filetype="pdf") as doc:
        text_parts = [page.get_text(sort=True) for page in doc]
    return "\n".join(text_parts).strip().translate(_LATIN_LIGATURES)


def _comparable_text(text: str) -> str:
    text = text.translate(_LATIN_LIGATURES)
    text = re.sub(r"(?m)^[ \t]*#{1,6}[ \t]+", "", text)
    text = re.sub(r"(?m)^[ \t]*(?:[•▪·●◦‣][ \t]*|[-*–][ \t]+)", "", text)
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", text)
    return re.sub(r"\s+", "", text)


def pdf_matches_text(pdf_bytes: bytes, full_text: str) -> bool:
    try:
        return _comparable_text(_extract_text_from_pdf_sync(pdf_bytes)) == _comparable_text(full_text)
    except (ValueError, RuntimeError):
        return False


async def extract_text_from_pdf_async(content: bytes) -> str:
    """Non-blocking wrapper; offloads fitz parsing off event loop."""
    return await asyncio.to_thread(_extract_text_from_pdf_sync, content)


def rewrite_pdf_layout(
    original_pdf_bytes: bytes,
    rewritten_text: str,
) -> bytes:
    return _rewrite_pdf_layout_sync(original_pdf_bytes, rewritten_text)


async def rewrite_pdf_layout_async(original_pdf_bytes: bytes, rewritten_text: str) -> bytes:
    """Non-blocking wrapper; offloads font/layout I/O off event loop."""
    return await asyncio.to_thread(_rewrite_pdf_layout_sync, original_pdf_bytes, rewritten_text)


def _rewrite_pdf_layout_sync(
    original_pdf_bytes: bytes,
    rewritten_text: str,
) -> bytes:
    """Replace Skills and Projects sections in the original PDF in-place.
    1. Preserves horizontal ruling lines across the page.
    2. Profiles section styles (headers, subheaders, body text, bullets).
    3. Blanks out the target section bodies via PyMuPDF native redaction.
    4. Writes replacement text back into the blanked areas using profiled typography.
    5. Re-draws preserved ruling lines.
    """
    if not original_pdf_bytes:
        return b""

    skills_text, projects_text = _split_rewritten_sections(rewritten_text)
    original_text = _extract_text_from_pdf_sync(original_pdf_bytes)
    expected = replace_sections_in_text(original_text, skills_text, projects_text)
    with fitz.open(stream=original_pdf_bytes, filetype="pdf") as doc:
        if not len(doc):
            return b""
        output_bytes = _patch_document(doc, skills_text, projects_text)
    return output_bytes if output_bytes and pdf_matches_text(output_bytes, expected) else b""


def _patch_document(doc, skills_text: str, projects_text: str) -> bytes:
    found = [0, 0]
    for page in doc:
        saved_lines = collect_ruling_lines(page)

        for index, (headers, replacement_text) in enumerate([
            (SKILLS_HEADERS, skills_text),
            (PROJECTS_HEADERS, projects_text),
        ]):
            if not replacement_text.strip():
                continue

            profile = profile_section(page, headers, doc=doc)
            if not profile:
                continue
            found[index] += 1

            rect = fitz.Rect(0, profile["y_clear_start"], page.rect.width, profile["y_bottom"])

            page.add_redact_annot(rect, fill=(1, 1, 1))
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)
            try:
                inserted = insert_section_text(page, profile, replacement_text)
            except Exception:
                return b""
            if not inserted:
                return b""

        restore_ruling_lines(page, saved_lines)

    if any(text.strip() and count != 1 for text, count in zip((skills_text, projects_text), found)):
        return b""
    return doc.tobytes(garbage=4, deflate=True, clean=True)


def replace_sections_in_text(original_text: str, new_skills: str, new_projects: str) -> str:
    """Replace skills and projects sections in original extracted resume text, preserving all other sections."""
    lines = original_text.splitlines(keepends=True)
    starts = []
    offset = 0
    for line in lines:
        if is_section_header(line):
            starts.append((offset, offset + len(line), normalize_header(line)))
        offset += len(line)
    edits = []
    additions = []
    newline = "\r\n" if "\r\n" in original_text else "\n"
    for headers, replacement, title in (
        (SKILLS_HEADERS, new_skills, "Skills"), (PROJECTS_HEADERS, new_projects, "Projects")
    ):
        if not replacement.strip():
            continue
        matches = [i for i, entry in enumerate(starts) if entry[2] in headers]
        if len(matches) > 1:
            continue
        body = newline.join(replacement.strip().splitlines())
        if not matches:
            additions.append(f"## {title}{newline}{body}{newline}")
            continue
        index = matches[0]
        start = starts[index][1]
        end = starts[index + 1][0] if index + 1 < len(starts) else len(original_text)
        old = original_text[start:end]
        suffix = re.search(r"(?:\r?\n)*$", old).group()
        if end < len(original_text) and not suffix:
            suffix = newline
        prefix = newline if start and original_text[start - 1] not in "\r\n" else ""
        edits.append((start, end, prefix + body + suffix))
    for start, end, body in reversed(sorted(edits, key=lambda edit: edit[0])):
        original_text = original_text[:start] + body + original_text[end:]
    for addition in additions:
        if original_text:
            original_text += newline if original_text.endswith(("\n", "\r")) else newline * 2
        original_text += addition
    return original_text


def _split_rewritten_sections(text: str) -> tuple[str, str]:
    """Split '## Skills\\n...\\n## Projects\\n...' into (skills_text, projects_text)."""
    skills = ""
    projects = ""

    cleaned = text.strip()
    skills_match = re.search(r"(?i)##\s*skills?\s*\n", cleaned)
    projects_match = re.search(r"(?i)##\s*projects?\s*\n", cleaned)

    if skills_match and projects_match:
        if skills_match.start() < projects_match.start():
            skills = cleaned[skills_match.end():projects_match.start()].strip()
            projects = cleaned[projects_match.end():].strip()
        else:
            projects = cleaned[projects_match.end():skills_match.start()].strip()
            skills = cleaned[skills_match.end():].strip()
    elif skills_match:
        skills = cleaned[skills_match.end():].strip()
    elif projects_match:
        projects = cleaned[projects_match.end():].strip()
    else:
        skills = cleaned

    return skills, projects


def extract_sections(text: str) -> dict[str, str | bool]:
    """Return {'skills': ..., 'projects': ...} pulled from resume text."""
    skills_text = _extract_section(text, SKILLS_HEADERS)
    projects_text = _extract_section(text, PROJECTS_HEADERS)

    if not skills_text and not projects_text:
        return {
            "skills": "",
            "projects": "",
            "_fallback": True,
            "_warning": "Could not detect Skills/Projects sections",
        }

    return {"skills": skills_text, "projects": projects_text}


def _extract_section(text: str, target_names: set[str]) -> str:
    """Extract the content of a named section from resume text."""
    lines = text.splitlines()
    result: list[str] = []
    capturing = False

    for line in lines:
        normalized = normalize_header(line)

        if normalized in target_names:
            capturing = True
            result = []
            continue

        if capturing:
            if is_section_header(line):
                break
            result.append(line)

    return "\n".join(result).strip()
