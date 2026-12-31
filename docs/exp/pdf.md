# PDF handling

The backend reads resume PDFs with PyMuPDF (`fitz`). PDF layout preservation is best-effort.

## 1. Sections

When both extracted editable section bodies are empty, the backend sends an SSE `warning` that only supported sections can be added. The frontend does not necessarily display it. Other resume text is preserved.

## 2. Render path

The primary path uses `rewrite_pdf_layout()` in `backend/app/services/pdf_extractor.py` to attempt an in-place edit of Skills and Projects. `pdf_matches_text()` compares normalized extracted text against the full selected text, not visual fidelity. Original styling and layout are not guaranteed.

If the source is absent or the in-place result fails verification, `render_resume_to_pdf()` in `backend/app/services/pdf_renderer.py` attempts a full-text WeasyPrint reflow. If importing WeasyPrint raises `ImportError` or `OSError`, it uses PyMuPDF instead. A WeasyPrint write failure does not trigger that fallback. The result is verified and may have a different layout. If neither result verifies, the PDF is unavailable; raw source or unrelated assets are not substituted.

The owner-only preview endpoint `GET /generate/{id}/preview-html` separately returns styled HTML of the selected text; the results viewer uses the PDF instead. Download verifies stored bytes or a fresh full-text render. It defaults to inline display and uses attachment only with `?download=true` or `?download=1`.

## 3. Delivery

Preview and download return `401` without a session, `404` for an absent or non-owned generation, and `400` if the generation is incomplete or lacks rewritten text. Download returns `503` if no PDF can be verified. Page size and count may change during reflow.
