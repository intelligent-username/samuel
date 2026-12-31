# Samuel API

Samuel is an LLM-powered resume rewriter. It reads a user's resume PDF, syncs GitHub repositories, matches public cached repositories against a target job description, rewrites the skills and projects sections, runs an ATS compatibility check, and streams progress live to the frontend.

## Base URL

```
http://localhost:8000
```

## Authentication

This API uses GitHub OAuth with session cookies. Protected endpoints require a valid `session` cookie. Health, login, callback, and logout do not require one. See the [Authentication guide](authentication.md) for details.

## Resource Groups

| Resource | Description |
| :--- | :--- |
| [Auth](endpoints/auth.md) | GitHub OAuth login, callback, session management, and logout |
| [GitHub](endpoints/github.md) | Sync and list cached GitHub repositories |
| [Resume](endpoints/resume.md) | Upload PDF resumes and store API keys |
| [Generate](endpoints/generate.md) | Start and stream the resume rewriting pipeline |
| [History](endpoints/history.md) | Browse and manage past generations |

## Quick Endpoint Reference

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Health check with database status |
| `GET` | `/auth/login` | Get GitHub OAuth authorization URL |
| `GET` | `/auth/callback` | Handle OAuth callback and set session |
| `GET` | `/auth/me` | Get current user profile |
| `POST` | `/auth/logout` | Clear session cookie |
| `POST` | `/github/sync` | Sync up to 100 owned, non-fork repositories |
| `GET` | `/github/repos` | List cached repositories |
| `POST` | `/resume/upload` | Upload a PDF resume |
| `POST` | `/resume/key` | Save an encrypted OpenRouter API key |
| `GET` | `/resume/key-status` | Check API key availability |
| `GET` | `/resume/resumes` | List uploaded resumes |
| `POST` | `/generate/` | Start a new resume generation |
| `GET` | `/generate/{id}/stream` | SSE stream for generation progress |
| `POST` | `/generate/{id}/stop` | Stop a running generation |
| `POST` | `/generate/{id}/retry` | Reset a failed generation to pending |
| `GET` | `/generate/{id}/preview-html` | Preview rewritten resume as styled HTML |
| `GET` | `/generate/{id}/download` | Download the rewritten resume as PDF |
| `GET` | `/history/` | List recent generations |
| `GET` | `/history/{id}` | Get generation details |
| `PATCH` | `/history/{id}` | Update a generation title |
| `DELETE` | `/history/{id}` | Delete a generation |
| `DELETE` | `/resume/resumes/{id}` | Delete a resume and its generations |

## SSE Streaming Skill Chain

The frontend connects to `GET /generate/{id}/stream` after creating a generation. The stream reports parsing, repository matching, section writing, and deterministic ATS evaluation. It emits `step-start`, `step-done`, `warning`, `ats_evaluation`, `ats_loop`, `ats_stagnation`, `output`, `done`, and `error` events. The `output` event contains raw resume text; `done` contains JSON. Retries finish on `threshold_met`, `stagnation`, or `max_iterations`, or as `single_pass` when no threshold is set.
