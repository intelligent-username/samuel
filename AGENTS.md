# Samuel Agent Guide

## Project Overview

**Samuel** is an LLM-based agentic resume rewriter. It reads a user's resume (PDF), fetches and caches GitHub repositories via GitHub's GraphQL API, ranks eligible public repositories against a target Job Description, rewrites supported skills and projects, runs an ATS compatibility check, and streams progress live to the frontend using Server-Sent Events (SSE).

---

## CRITICAL RULES

### Do NOT modify UI unless explicitly asked
The frontend features a strict **Neumorphic design system** styled with CSS variables and stylesheets imported from `globals.css`. Do not touch or modify components, typography, layout, themes, spacing, or neumorphic box-shadow structures unless explicitly requested. Refer to docs/guides/style-guide.html for the style guide.

### Keep code minimalistic & clean
Avoid unnecessary abstractions, defensive programming for impossible states, boilerplate, or over-engineering. Write minimal, direct code following existing patterns. Do not add comments unless the logic is genuinely non-obvious.

### Data & Resume Integrity (No Hallucinations)
- **Do NOT invent** skills, experience, or projects that do not exist in the user's resume or synchronized GitHub repositories.
- **Do NOT modify** resume sections outside of the **Skills** and **Projects** sections. Other sections (e.g., Contact, Education, Work Experience timeline) must remain untouched.

### Security and Key Encryption
- **Never store raw API keys** or access tokens. The user's OpenRouter API key and GitHub OAuth token must be encrypted at rest in the database using Fernet symmetric encryption (using `ENCRYPTION_KEY` from the environment).
- **Never log** raw PDF content, full job descriptions, or decrypted API keys.
- **Never commit** `.env` files, Docker secrets, or credential material.

### GitHub API Usage
- **Do NOT** make REST calls to the GitHub API for repository data. Always use the single query GitHub GraphQL client to fetch repository info (name, description, README, stars, languages, topics).
- The auth flow (`routers/auth.py`) uses GitHub REST endpoints (`/user`, `/login/oauth/access_token`) — this is the only exception.

---

## Architecture

```
User (Browser) 
  ↔ Next.js App (pnpm / App Router) [Port 3000]
  ↔ FastAPI Backend (Python 3.12 / uv) [Port 8000]
      ├── PostgreSQL 16 + pgvector Database
      ├── LLM Client (optional Groq, OpenRouter fallback)
      └── SSE Streaming Response
```

### Stack Components
- **Frontend:** Next.js 14+, TypeScript, CSS stylesheets, pnpm package manager.
- **Backend:** FastAPI, Python 3.12, async SQLAlchemy (2.0+), Alembic, PyMuPDF for PDF extraction and layout editing, and full-text PDF rendering.
- **Database:** PostgreSQL 16 with pgvector; stores repository data and user/resume state.
- **LLMs:** Optional Groq models are tried first, followed by OpenRouter. An OpenRouter key remains required.

---

## Project Structure — Key Files

### Backend (`backend/app/`)

| File / Directory | Purpose |
| :--- | :--- |
| `main.py` | FastAPI application entrypoint, CORS config, and startup/lifespan tasks (e.g., debug file cleanup). |
| `config.py` | Application settings and environment variable definitions. |
| `database.py` | SQLAlchemy async database engine and session manager. |
| `models/` | SQLAlchemy ORM database models (`user.py`, `repository.py`, `resume.py`, `generation.py`). |
| `schemas/` | Pydantic models for validation and request/response serialization. |
| `routers/` | Endpoint definitions grouped by feature (`auth.py`, `github.py`, `resume.py`, `generate.py`, `history.py`). |
| `services/` | Integration services: `auth.py`, `github_graphql.py`, `pdf_extractor.py`, `encryption.py` (Fernet). |
| `skills/` | Individual sub-agent skills (prompts & runners). |
| `orchestrator.py` | Orchestrates three LLM-backed steps and deterministic ATS scoring. |
| `ats.py` | Canonical ATS import path (`from app.ats import ATS`). `services/ats.py` is implementation only. |
| `utils/llm.py` | Chat completion client using optional Groq and OpenRouter fallback. |

### Frontend (`frontend/src/`)

| File / Directory | Purpose |
| :--- | :--- |
| `app/globals.css` | Imports the theme and component stylesheets under `app/css/`. |
| `app/layout.tsx` | Root layout importing global styles and defining metadata. |
| `app/page.tsx` | Login page directing users to GitHub OAuth. |
| `app/dashboard/page.tsx` | Main user workspace: resume upload, JD paste, API key input, sync button. |
| `app/dashboard/results/[id]/page.tsx` | SSE progress list and interactive preview of the rewritten resume. |
| `app/dashboard/history/page.tsx` | Legacy redirect to the history page at `app/history/page.tsx`. |
| `lib/api.ts` | Frontend wrapper for fetching FastAPI backend endpoints. |
| `lib/types.ts` | Frontend TypeScript definitions mirroring backend Pydantic schemas. |

---

## The Agentic Skill Chain

The `Orchestrator` (`backend/app/orchestrator.py`) streams three LLM-backed steps and deterministic ATS scoring via SSE. The writer may retry with ATS feedback; prompt and response debug dumps are not written.

```
[Job Description Text]
  │
  ▼
[Step 1: JD Parser] (jd_parser.md + jd_parser.py)
  │  ├── Role: Senior Technical Recruiter
  │  └── Output: Pydantic model `JDRequirements` (keywords, skills, seniority, requirements)
  ▼
[Step 2: Project Matcher] (project_matcher.md + project_matcher.py)
  │  ├── Role: Technical Matcher
  │  └── Output: Ranked repositories with verified source facts and relevance scores
  ▼
[Step 3: Resume Writer] (resume_writer.md + projects_writer.md + resume_writer.py)
  │  ├── Role: Senior Resume Writer
  │  └── Output: Evidence-backed Skills and Projects section bodies
  ▼
[Step 4: ATS Checker] (app.ats / services/ats.py)
     ├── Role: Deterministic match estimate
     └── Output: Score and report; the best valid attempt is selected
```

### Skill Prompt & Runner Conventions
The LLM-backed skills use prompt templates and runners in `backend/app/skills/`:
1. **A Prompt Template (`.md`):** Describes the task, input placeholders, and output constraints or JSON schema.
2. **A Runner Class (`.py`):** Loads templates, calls `LLMClient`, and validates or handles responses. The writer uses separate Skills and Projects templates.

---

## Coding Conventions

### Backend (Python)
- **Code Style:** Checked with `ruff`. Use Python 3.12 native union type hints (e.g. `str | None`).
- **Database & Async:** Always use async SQLAlchemy engines, sessions, and database queries.
- **Pydantic Validation:** Every request and response payload must be validated via Pydantic. Use Pydantic's `response_model` option in `LLMClient.complete` for structured JSON output.
- **Testing:** Put tests under `backend/tests/`. Run via `uv run pytest`. Always mock external LLM and GitHub API requests.

### Frontend (Next.js / React)
- **Package Manager:** Use `pnpm`. Do NOT use `npm` or `yarn`. A `pnpm-lock.yaml` file must be committed.
- **TypeScript:** Fully typed components, api calls, and state variables.
- **Naming Conventions:** `PascalCase` for React components, `camelCase` for variables/functions, and `kebab-case` for file/directory names.
- **SSE Streaming:** Use the browser-native `EventSource` on the frontend to consume backend streams. Update states and animations React-side in real-time as steps transition.

---

## Data Flow & SSE Events

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Frontend
    participant Backend
    participant LLM as Groq or OpenRouter
    participant DB as PostgreSQL

    User->>Frontend: Click "Generate Rewritten Resume"
    Frontend->>Backend: POST /generate/ (resume_id, job_description, ats_threshold)
    Backend->>DB: Create Generation record (pending)
    Backend->>Frontend: Return pending GenerationResponse with id
    Frontend->>Backend: Connect to GET /generate/{id}/stream
    Note over Backend: Starts Async Generator for SSE
    Backend->>DB: Load context and cached user repos
    
    Backend->>Frontend: Event: step-start {"step": "jd_parser", "message": "..."}
    Backend->>LLM: Parse JD text
    LLM-->>Backend: Return JDRequirements JSON
    Backend->>Frontend: Event: step-done {"step": "jd_parser", "summary": "..."}

    Backend->>Frontend: Event: step-start {"step": "project_matcher", "message": "..."}
    Backend->>LLM: Rank repos against requirements
    LLM-->>Backend: Return ranked repos JSON
    Backend->>Frontend: Event: step-done {"step": "project_matcher", "summary": "..."}

    Backend->>Frontend: Event: step-start {"step": "resume_writer", "message": "..."}
    Backend->>LLM: Rewrite supported skills and projects separately
    LLM-->>Backend: Return section drafts
    Backend->>Frontend: Event: step-done {"step": "resume_writer", "summary": "..."}

    Backend->>Frontend: Event: step-start {"step": "ats_checker", "message": "..."}
    Note over Backend: Score deterministically and retry when applicable
    Backend->>Frontend: Event: step-done {"step": "ats_checker", "summary": "..."}
    Backend->>Frontend: Event: ats_evaluation {"score": 85, "threshold": 80, "will_retry": false, "iteration": 1}

    Backend->>DB: Update Generation (completed, save final data)
    Backend->>Frontend: Event: output (plain selected resume text)
    Backend->>Frontend: Event: done {"generation_id": "...", "ats_score": 85, "ats_scores": [85], "exit_reason": "threshold_met", "iterations": [{"iteration": 1, "score": 85}], "rewritten_resume": "...", "pdf_url": "..."}
```
