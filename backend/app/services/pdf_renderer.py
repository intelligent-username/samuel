import html as html_module
import json
from functools import lru_cache
from io import BytesIO
from textwrap import dedent

import fitz


_CSS = dedent("""
    body { font-family: 'Helvetica', 'Arial', sans-serif; font-size: 11pt;
           line-height: 1.5; margin: 0.75in; color: #1a1a1a; }
    h1 { font-size: 18pt; margin-bottom: 4pt; }
    h2 { font-size: 13pt; border-bottom: 1px solid #333; padding-bottom: 3pt;
         margin-top: 16pt; margin-bottom: 6pt; }
    h3 { font-size: 11pt; font-weight: bold; margin-top: 8pt; }
    ul { margin: 4pt 0; padding-left: 18pt; }
    li { margin-bottom: 2pt; }
    p { margin: 4pt 0; }
    .section { margin-bottom: 12pt; }
""")


@lru_cache(maxsize=128)
def _text_to_html(text: str) -> str:
    """Turn resume text into HTML for preview and PDF rendering."""
    cleaned_text = text.strip()
    try:
        parsed = json.loads(cleaned_text)
    except (ValueError, TypeError):
        parsed = None
    if (isinstance(parsed, dict) and set(parsed) == {"skills", "projects"}
            and all(isinstance(parsed[key], str) for key in parsed)):
        cleaned_text = f"## Skills\n\n{parsed['skills']}\n\n## Projects\n\n{parsed['projects']}"

    lines = cleaned_text.split("\n")
    parts: list[str] = []
    in_ul = False

    for line in lines:
        stripped = line.strip()
        if not stripped:
            if in_ul:
                parts.append("</ul>")
                in_ul = False
            parts.append("<br>")
            continue

        if stripped.startswith("# "):
            if in_ul:
                parts.append("</ul>")
                in_ul = False
            parts.append(f"<h1>{html_module.escape(stripped[2:])}</h1>")
        elif stripped.startswith("## "):
            if in_ul:
                parts.append("</ul>")
                in_ul = False
            parts.append(f"<h2>{html_module.escape(stripped[3:])}</h2>")
        elif stripped.startswith("### "):
            if in_ul:
                parts.append("</ul>")
                in_ul = False
            parts.append(f"<h3>{html_module.escape(stripped[4:])}</h3>")
        elif stripped.startswith(("- ", "• ", "* ", "▪ ", "– ", "· ")):
            if not in_ul:
                parts.append("<ul>")
                in_ul = True
            content = stripped[2:].strip()
            parts.append(f"<li>{html_module.escape(content)}</li>")
        else:
            if in_ul:
                parts.append("</ul>")
                in_ul = False
            parts.append(f"<p>{html_module.escape(stripped)}</p>")

    if in_ul:
        parts.append("</ul>")

    return "\n".join(parts)


def _build_html(resume_html: str) -> str:
    return dedent(f"""\
        <!DOCTYPE html>
        <html>
        <head>
          <meta charset="utf-8">
          <style>
            {_CSS}
          </style>
        </head>
        <body>
          {resume_html}
        </body>
        </html>
    """)


def render_resume_to_pdf(resume_text: str) -> bytes:
    """Render resume_text to PDF bytes via WeasyPrint preserving CSS."""
    try:
        from weasyprint import HTML
    except (ImportError, OSError):
        return _render_with_fitz(resume_text)
    resume_html = _text_to_html(resume_text)
    html_content = _build_html(resume_html)
    return HTML(string=html_content).write_pdf()


def _render_with_fitz(resume_text: str) -> bytes:
    buffer = BytesIO()
    writer = fitz.DocumentWriter(buffer)
    story = fitz.Story(html=_build_html(_text_to_html(resume_text)))
    page_rect = fitz.paper_rect("a4")
    body_rect = page_rect + (36, 36, -36, -36)
    more = True
    while more:
        device = writer.begin_page(page_rect)
        more, _ = story.place(body_rect)
        story.draw(device)
        writer.end_page()
    writer.close()
    return buffer.getvalue()
