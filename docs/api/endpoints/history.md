# History

Endpoints for browsing and retrieving past resume generations. All endpoints require authentication via the `session` cookie.

## Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/history/` | List recent generations (last 20, newest first) |
| `GET` | `/history/{id}` | Get full details for a specific generation |
| `PATCH` | `/history/{id}` | Update a generation title |
| `DELETE` | `/history/{id}` | Delete a generation |

## List Generations

`GET /history/`

Returns the 20 most recent generations for the authenticated user, ordered by creation date (newest first).

### Response

#### 200 OK

The following response is abbreviated.

```json
[
  {
    "id": "660e8400-e29b-41d4-a716-446655440001",
    "status": "completed",
    "rewritten_resume_text": "# John Doe\n\n## Skills\nPython, TypeScript, React, FastAPI...\n\n## Projects\n...",
    "ats_report": {
      "score": 85,
      "details": {
        "issues": [],
        "warnings": ["Missing recommended keyword: 'kubernetes'"],
        "missing_keywords": ["kubernetes"],
        "breakdown": {}
      },
      "raw_report": "{\"score\": 85, \"passed\": true, \"issues\": [], \"warnings\": [\"Missing recommended keyword: 'kubernetes'\"], \"missing_keywords\": [\"kubernetes\"], \"breakdown\": {}}"
    },
    "created_at": "2025-07-02T10:30:00Z",
    "completed_at": "2025-07-02T10:32:15Z"
  }
]
```

The list view returns the full `GenerationResponse` shape for each item, including `job_description_text`, `title`, `rewritten_resume_text`, `ats_report`, `ats_scores`, `iterations`, `ats_threshold`, `ats_max_iterations`, and `ats_exit_reason`. The selected score is `ats_report.score`; attempt scores are chronological. The built-in evaluator stores its complete report as a JSON string in `raw_report`. The example abbreviates its breakdown. Use `GET /history/{id}` for a single record.

#### 401 Unauthorized

```json
{
  "detail": "Not authenticated"
}
```

### Example

```bash
curl -X GET "http://localhost:8000/history/" \
  -H "Cookie: session=..."
```

## Get Generation Details

`GET /history/{generation_id}`

Returns the full generation record including the rewritten resume text and the ATS report.

### Path Parameters

| Parameter | Type | Description |
| :--- | :--- | :--- |
| `generation_id` | UUID | The generation ID |

### Response

#### 200 OK

The following response is abbreviated.

```json
{
  "id": "660e8400-e29b-41d4-a716-446655440001",
  "status": "completed",
  "rewritten_resume_text": "# John Doe\n\n## Skills\nPython, TypeScript, React, FastAPI...\n\n## Projects\n...",
  "ats_report": {
    "score": 85,
    "details": {
      "issues": [],
      "warnings": ["Missing recommended keyword: 'kubernetes'"],
      "missing_keywords": ["kubernetes"],
      "breakdown": {}
    },
    "raw_report": "{\"score\": 85, \"passed\": true, \"issues\": [], \"warnings\": [\"Missing recommended keyword: 'kubernetes'\"], \"missing_keywords\": [\"kubernetes\"], \"breakdown\": {}}"
  },
  "created_at": "2025-07-02T10:30:00Z",
  "completed_at": "2025-07-02T10:32:15Z"
}
```

#### 404 Not Found

```json
{
  "detail": "Generation not found"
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
curl -X GET "http://localhost:8000/history/660e8400-e29b-41d4-a716-446655440001" \
  -H "Cookie: session=..."
```

## Update Generation Title

`PATCH /history/{generation_id}`

Updates the custom title for a generation and returns the full generation record. The required `title` field has a maximum of 255 characters before trimming. Leading and trailing whitespace is removed; an empty or whitespace-only title clears the stored value. An invalid body returns 422; an unknown or unowned generation returns 404 `Generation not found`.

```json
{
  "title": "Backend role at Acme"
}
```

### Example

```bash
curl -X PATCH "http://localhost:8000/history/660e8400-e29b-41d4-a716-446655440001" \
  -H "Cookie: session=..." \
  -H "Content-Type: application/json" \
  -d '{"title": "Backend role at Acme"}'
```

## Delete Generation

`DELETE /history/{generation_id}`

Deletes one generation and attempts to remove its debug files. Returns `{"message": "Generation deleted"}`. An unknown or unowned generation returns 404 `Generation not found`.

### Example

```bash
curl -X DELETE "http://localhost:8000/history/660e8400-e29b-41d4-a716-446655440001" \
  -H "Cookie: session=..."
```
