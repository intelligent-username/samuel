# Samuel

![Saul and David by Rembrandt, 1651](docs/imgs/cover.jpg)

Samuel is my LLM-based resume writer. Give it a job description and your current resume, optionally syncing GitHub repos. It selects relevant, supported skills and project facts, then rewrites the Skills and Projects sections. The deterministic match score is an estimate, not a prediction of how a real Applicant Tracking System will rank your resume.

You can set a target score. Rewrites stop when the target is met, progress stagnates, or the iteration cap is reached. Samuel selects the highest-scoring valid rewrite, keeping the first on ties. Attempt scores remain visible in chronological order.

## Prerequisites

- Python 3.12 and uv for backend development outside Docker
- Node.js and pnpm 9+ for frontend development outside Docker
- Docker + Docker Compose for the Compose setup
- [GitHub OAuth App](https://github.com/settings/developers) (register one with callback URL `http://localhost:3000/auth/callback`)
- OpenRouter API key (or users supply their own)

## Quick Start

Make sure Docker Desktop is running first. Set `CLONE_URL` to your repository clone URL before cloning.

```bash
# 1. Clone and enter
git clone "$CLONE_URL" samuel && cd samuel

# 2. Configure environment variables
cp .env.example .env            # Open .env and set GITHUB_CLIENT_ID
                                # and GITHUB_CLIENT_SECRET (from GitHub OAuth)
                                # Make sure to fill in the rest of the .env file

# 3. Start everything
docker compose watch            # Hot-reload mode for development
                                # `up` also runs development services

# Or build the image first:
# docker compose up --build
```

Compose runs development servers and does not run Alembic automatically. The backend creates missing tables at startup; existing databases may require migrations.

|    Service  |           URL         |
|-------------|-----------------------|
| Frontend    | http://localhost:3000 |
| Backend API | http://localhost:8000 |

You can go to [http://localhost:8000/health](http://localhost:8000/health) real quick to check if the backend is running.

## Usage Flow

1. Open http://localhost:3000 → *Login with GitHub*.
2. Optionally, click `Sync Repos` to fetch owned non-fork repos.
3. Set your `OpenRouter API Key` unless a server key is configured.
4. Upload your current resume as **PDF**.
5. Paste a job description.
6. Click `Generate Rewritten Resume`.
7. Review the result and download the PDF if available; otherwise, the text is shown.

## Development (without Docker)

Use separate terminals for the backend and frontend. The backend reads `.env` relative to its current directory; configure environment variables or a backend-local file. A running PostgreSQL 16 database with pgvector is required. The Docker database example below is optional if PostgreSQL is already running.

```bash
# Backend
cd backend
uv sync --extra dev
uv run alembic upgrade head
uv run uvicorn app.main:app --reload --port 8000
```

```bash
# Frontend
cd frontend
pnpm install
pnpm dev
```

```bash
# Database
docker compose up -d db
```

## Commands

| Command | What |
|---------|------|
| `docker compose up --build` | Development stack |
| `cd backend && uv run pytest` | Backend tests |
| `cd backend && uv run alembic upgrade head` | Run migrations |
| `cd backend && uv run ruff check .` | Lint backend |
| `cd frontend && pnpm run lint` | Lint frontend |

## Architecture

```
User → Next.js → FastAPI → Orchestrator
                               ├── JD Parser (LLM)
                               ├── Project Matcher (LLM-ranked)
                               ├── Resume Writer (LLM)
                               └── ATS Checker (deterministic)
                     → SSE stream → User sees live progress
```

PDF layout preservation is best-effort. Samuel verifies the in-place rewrite against the full text. If that fails, it tries a verified full-text reflow, which may change the layout. If neither succeeds, the PDF is unavailable.

The orchestrator parses the job description, ranks verified synced repos, and makes separate evidence-based calls for Skills and Projects when evidence exists. Skills must be supported by the resume or synced repos; project bullets use source facts, without invented metrics. The deterministic ATS check then scores the result.
