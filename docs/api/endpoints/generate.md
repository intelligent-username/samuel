# Generate

Endpoints for creating resume generations and streaming results. All endpoints require authentication via the `session` cookie.

## Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `POST` | `/generate/` | Start a new resume generation |
| `GET` | `/generate/{id}/stream` | SSE stream with real-time generation progress |
| `POST` | `/generate/{id}/stop` | Stop a running generation |
| `POST` | `/generate/{id}/retry` | Reset a failed generation to pending |
| `GET` | `/generate/{id}/preview-html` | Preview the rewritten resume as styled HTML |
| `GET` | `/generate/{id}/download` | Download the rewritten resume as a PDF |

## Start Generation

`POST /generate/`

Creates a new generation record in `pending` status and returns its ID. The frontend then connects to the SSE stream to run the skill chain. Validates resume ownership and API key availability before creating the record.

### Request Body

```json
{
  "resume_id": "550e8400-e29b-41d4-a716-446655440000",
  "job_description": "We are looking for a senior software engineer with 5+ years of experience in Python...",
  "ats_threshold": 80
}
```

| Field | Type | Required | Description |
| :--- | :--- | :--- | :--- |
| `resume_id` | UUID | Yes | ID of an uploaded resume (must belong to the user) |
| `job_description` | string | Yes | Target job description text, 10-24000 chars |
| `ats_threshold` | int or null | No | ATS target 0-100. Set `0` explicitly for a single pass |
| `ats_max_iterations` | int or null | No | Maximum attempts, 5-7, including the first attempt |

### Response

#### 200 OK

Abbreviated response:

```json
{
  "id": "660e8400-e29b-41d4-a716-446655440001",
  "status": "pending",
  "rewritten_resume_text": null,
  "ats_report": null,
  "created_at": "2025-07-02T10:30:00Z",
  "completed_at": null
}
```

#### 400 Bad Request

OpenRouter API key is not set.

```json
{
  "detail": "OpenRouter API key not configured"
}
```

#### 404 Not Found

Resume not found or belongs to another user.

```json
{
  "detail": "Resume not found"
}
```

#### 401 Unauthorized

```json
{
  "detail": "Not authenticated"
}
```

### Example

```bash
curl -X POST "http://localhost:8000/generate/" \
  -H "Cookie: session=..." \
  -H "Content-Type: application/json" \
  -d '{
    "resume_id": "550e8400-e29b-41d4-a716-446655440000",
    "job_description": "We are looking for a senior software engineer with 5+ years of experience in Python...",
    "ats_threshold": 80
  }'
```

## Stream Generation

`GET /generate/{generation_id}/stream`

Returns a Server-Sent Events (SSE) stream for an authenticated owner. Missing sessions receive `401`; absent or non-owned generations receive `404`. Live streams emit progress events, while completed generations replay cached step summaries and results.

Completed generations with rewritten text replay first. Otherwise, an active generation or a non-pending state returns `409`. The conflict guard is process-local; an overlapping stream can also close before emitting events.

On a stream interruption, the frontend checks `GET /history/{id}` with backoff while the generation is pending or running. Completed results can be replayed. Restart failed or incomplete results explicitly with `POST /generate/{id}/retry` before reconnecting.

The pipeline parses the JD, ranks verified synced repositories, rewrites supported sections, and runs a deterministic ATS check. The writer makes separate evidence-based calls for Skills and Projects when supported, grouped under the `resume_writer` step. The score estimates match; it does not predict a real ATS decision.

### Path Parameters

| Parameter | Type | Description |
| :--- | :--- | :--- |
| `generation_id` | UUID | The generation ID returned from `POST /generate/` |

### SSE Events

| Event | Payload | Description |
| :--- | :--- | :--- |
| `step-start` | `{"step": "jd_parser"}` | A pipeline step has begun |
| `step-done` | `{"step": "jd_parser"}` | A pipeline step has completed |
| `warning` | `{"message": "..."}` | No editable headings detected; only supported sections can be added |
| `ats_evaluation` | `{"score": 82, "threshold": 80, "will_retry": false, "iteration": 1}` | Deterministic ATS score for one iteration |
| `ats_loop` | `{"iteration": 2, "score": 78, "threshold": 80}` | Retry iteration started because score is below threshold |
| `ats_stagnation` | `{"window": 3, "min_gain": 0.03, "scores_slice": [...]}` | Loop stopped early because scores stopped improving |
| `output` | rewritten resume text | Final rewritten resume text |
| `done` | `{"generation_id": "...", "ats_score": 85, "ats_scores": [...], "exit_reason": "...", "iterations": [...]}` | Pipeline completed. `exit_reason` is one of `single_pass`, `threshold_met`, `stagnation`, `max_iterations` |
| `error` | `{"message": "..."}` | An error occurred during generation |

`exit_reason` values: `single_pass` for a single pass, `threshold_met` when score reaches threshold, `stagnation` when early break triggers, `max_iterations` when the loop hits `ats_max_iterations` (5-7 attempts, including the first).

The highest-scoring valid attempt supplies the output, PDF, `ats_report.score`, and `done.ats_score`. The first attempt wins ties. `ats_scores` and `iterations` retain chronological attempt scores, including failed evaluations recorded as zero.

### Steps

| Step | Name | Type | Purpose |
| :--- | :--- | :--- | :--- |
| 1 | `jd_parser` | LLM | Extract structured requirements from the job description |
| 2 | `project_matcher` | LLM | Rank cached GitHub repos against the JD requirements |
| 3 | `resume_writer` | LLM | Rewrite the skills and projects sections of the resume |
| 4 | `ats_checker` | Deterministic | Score each attempt; stop at threshold, stagnation, or the iteration cap |

### Example

```bash
curl -X GET "http://localhost:8000/generate/660e8400-e29b-41d4-a716-446655440001/stream" \
  -H "Cookie: session=..."
```

Abbreviated stream output for the request above:

```
event: ats_evaluation
data: {"score": 85, "threshold": 80, "will_retry": false, "iteration": 1}

event: output
data: Selected resume text

event: done
data: {"generation_id": "660e8400-e29b-41d4-a716-446655440001", "ats_score": 85, "ats_scores": [85], "iterations": [{"iteration": 1, "score": 85}], "exit_reason": "threshold_met"}
```

## Stop Generation

`POST /generate/{generation_id}/stop`

Stops a running generation, cancels the active task, and marks the record as failed.

```bash
curl -X POST "http://localhost:8000/generate/660e8400-e29b-41d4-a716-446655440001/stop" \
  -H "Cookie: session=..."
```

## Retry Generation

`POST /generate/{generation_id}/retry`

Resets a failed generation to `pending` so it can run again. Clears rewritten text, ATS report, and completion time.

```bash
curl -X POST "http://localhost:8000/generate/660e8400-e29b-41d4-a716-446655440001/retry" \
  -H "Cookie: session=..."
```

## Preview HTML

`GET /generate/{generation_id}/preview-html`

Returns styled HTML of the selected rewritten resume for the in-app previewer. The generation must be completed and have rewritten text.

- `401`: no authenticated session.
- `404`: generation absent or not owned by the user.
- `400`: generation is not completed or has no rewritten text.

```bash
curl -X GET "http://localhost:8000/generate/660e8400-e29b-41d4-a716-446655440001/preview-html" \
  -H "Cookie: session=..."
```

## Download PDF

`GET /generate/{generation_id}/download`

Returns a verified PDF of the selected rewrite. Requires the generation to have a `completed` status.

### Path Parameters

| Parameter | Type | Description |
| :--- | :--- | :--- |
| `generation_id` | UUID | The generation ID |

### Response

#### 200 OK

Returns a PDF file with `Content-Type: application/pdf`. Stored bytes are checked against selected text; otherwise, a full-text reflow is rendered and verified. Display defaults to `inline`. It uses `attachment` only with `?download=true` or `?download=1`. The filename comes from the generation title or falls back to `generated_resume.pdf`.

#### 401 Unauthorized

No authenticated session.

#### 400 Bad Request

Generation is not completed or no rewritten text is available.

```json
{
  "detail": "Generation not completed yet"
}
```

#### 404 Not Found

The generation is absent or belongs to another user.

```json
{
  "detail": "Generation not found"
}
```

#### 503 Service Unavailable

Neither stored bytes nor a full-text render could be verified against the selected text.

### Example

```bash
curl -X GET "http://localhost:8000/generate/660e8400-e29b-41d4-a716-446655440001/download" \
  -H "Cookie: session=..." \
  -o rewritten-resume.pdf
```

## Fallbacks

- Missing editable headings: only sections supported by source evidence can be added.
- PDF rendering: an in-place rewrite is verified first, then a full-text reflow is attempted. Unverified source or unrelated asset bytes are never used as fallback.
- Filename: path and reserved characters are stripped; an empty title falls back to `generated_resume.pdf`.
