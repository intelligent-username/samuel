# Getting Started

Run Samuel locally with Docker and generate your first rewritten resume within minutes.

## Prerequisites

- Docker and Docker Compose installed on your machine
- A GitHub account to register an OAuth App
- An OpenRouter API key for LLM access

## Step 1: Clone the Repository

Set `CLONE_URL` to your repository clone URL before cloning.

```bash
git clone "$CLONE_URL" samuel
cd samuel
```

## Step 2: Register a GitHub OAuth App

1. Go to GitHub Settings > Developer settings > OAuth Apps and click "New OAuth App".
2. Set the Application name to "Samuel (Local)".
3. Set the Homepage URL to `http://localhost:3000`.
4. Set the Authorization callback URL to `http://localhost:3000/auth/callback`.
5. Click "Register application".
6. Copy the Client ID and generate a Client Secret. Save both for the next step.

## Step 3: Configure Environment Variables

Copy the example environment file and fill in the required values.

```bash
cp .env.example .env
```

The backend supports these variables:

| Variable | Description |
| :--- | :--- |
| `GITHUB_CLIENT_ID` | Your GitHub OAuth App client ID |
| `GITHUB_CLIENT_SECRET` | Your GitHub OAuth App client secret |
| `OPENROUTER_API_KEY` | Server key for LLM access; takes precedence over saved user keys and hides dashboard key entry when configured |
| `GROQ_API_KEY` | Optional server key; Groq models are tried first, followed by one OpenRouter fallback. An OpenRouter key is still required |
| `SESSION_SECRET` | Random string for session signing |
| `ENCRYPTION_KEY` | Stable secret used to derive the Fernet key for stored tokens; it need not be Fernet-formatted (generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`) |
| `DATABASE_URL` | PostgreSQL connection string (`postgresql+asyncpg://samuel:samuel_dev_only@localhost:5432/samuel` by default) |
| `ATS_PROVIDER` | ATS engine name (default `llm`, a legacy name for the deterministic engine) |
| `ATS_MAX_ITERATIONS` | Maximum attempts, including the first, 5-7 (default 6) |
| `ATS_STAGNATION_WINDOW` | Number of successive score changes checked for early break (default 3) |
| `ATS_MIN_GAIN` | Min relative gain to keep retrying (default 0.03) |
| `ATS_THRESHOLD_DEFAULT` | Unused backend setting, 0-100 (default 80); does not set the dashboard value |
| `SECURE_COOKIE` | Set `true` to require HTTPS for the session cookie |
| `DEBUG_DIR` | Directory used for debug-file cleanup; prompts and responses are not logged there |
| `LOG_LEVEL` | Forwarded by Compose but not read by backend settings |

The supplied Docker Compose file forwards only explicitly listed variables. ATS settings, `SECURE_COOKIE`, and `DEBUG_DIR` need explicit forwarding to reach the backend container; placing them in `.env` alone does not forward them. Compose fixes its internal database URL rather than forwarding `DATABASE_URL` from `.env`.

## Step 4: Start the Application

```bash
docker compose up --build
```

This starts three development services: PostgreSQL on port 5432, FastAPI on port 8000, and Next.js on port 3000. Compose does not run Alembic automatically. The backend creates missing tables at startup; existing databases may require migrations.

## Step 5: Log In with GitHub

Open `http://localhost:3000` in your browser. Click "Login with GitHub" and authorize the application. You are redirected to the dashboard.

## Step 6: Prepare Your Data

1. Optionally, click "Sync Repos" to fetch owned non-fork GitHub repos.
2. Upload your resume as a PDF file.
3. Enter your OpenRouter API key unless a server key is configured.
4. Paste a job description into the text area.

## Step 7: Generate Your Rewritten Resume

Click "Generate Rewritten Resume". The frontend shows JD parsing, project matching, resume writing, and deterministic ATS checking. Within the writing step, separate evidence-based calls handle Skills and Projects; calls are skipped when a section has no evidence. Skills come from the resume or verified synced repos; project bullets use source facts, not invented metrics.

The score estimates job-description match; it does not predict a real ATS decision. The dashboard target ranges from 70 to 100, starts at 80, and remembers your choice independently of `ATS_THRESHOLD_DEFAULT`. With a target set, retries stop at the threshold, stagnation, or the iteration cap, which includes the first attempt. The highest-scoring valid rewrite is selected, with the first kept on ties. Scores remain in chronological order.

PDF layout preservation is best-effort. Samuel verifies an in-place rewrite against the full text, then tries a verified full-text reflow if needed. Reflow may change the layout. If neither succeeds, the PDF is unavailable.

## Development Without Docker

To run the services individually for development:

**Backend** (requires Python 3.12 and `uv`):

```bash
cd backend
uv sync --extra dev
uv run uvicorn app.main:app --reload --port 8000
```

**Frontend** (requires Node.js and `pnpm`):

```bash
cd frontend
pnpm install
pnpm dev
```

**Database**: You need a running PostgreSQL 16 instance with the `pgvector` extension enabled. Set the `DATABASE_URL` environment variable to point to it. The backend reads `.env` relative to its current working directory, so a root `.env` is not loaded when running from `backend/`.

## Troubleshooting

| Problem | Likely Cause | Solution |
| :--- | :--- | :--- |
| OAuth callback returns 400 "State mismatch" | The `oauth_state` cookie expired or is missing | Click "Login with GitHub" again from the frontend |
| Repository sync returns 502 | GitHub token is expired or revoked | Log out and log in again to refresh the token |
| Generation creation fails with "OpenRouter API key not configured" | No OpenRouter API key configured | Save a key via the dashboard or set `OPENROUTER_API_KEY` in `.env` |
| PDF download unavailable | Neither in-place rewriting nor full-text reflow produced a verified PDF | Review the text preview and check PDF rendering support |
| Frontend shows CORS errors | Backend is not running or origin mismatch | Ensure the backend runs on port 8000 and the frontend on port 3000 |
| Database connection error | PostgreSQL is not running or `DATABASE_URL` is wrong | Check Docker Compose logs and verify the connection string |
