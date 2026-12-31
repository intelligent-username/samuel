# Resume

Endpoints for uploading PDF resumes and managing OpenRouter API keys. All endpoints require authentication via the `session` cookie.

## Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `POST` | `/resume/upload` | Upload a PDF resume and extract its text |
| `POST` | `/resume/key` | Save an encrypted OpenRouter API key |
| `GET` | `/resume/key-status` | Check whether an API key is available |
| `GET` | `/resume/resumes` | List all uploaded resumes |
| `DELETE` | `/resume/resumes/{id}` | Delete a resume and its generations |

## Upload Resume

`POST /resume/upload`

Uploads a PDF file, extracts its text content using PyMuPDF, and stores both the file and the extracted text in the database. The filename must end in `.pdf`, case-insensitively. The size limit is 10 MiB.

### Request

Multipart form data with a single field `file`.

| Field | Type | Required | Description |
| :--- | :--- | :--- | :--- |
| `file` | file | Yes | PDF file, max 10 MiB |

### Response

#### 200 OK

```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "original_filename": "resume.pdf",
  "extracted_text": "John Doe\nSoftware Engineer\nSkills\nPython\nProjects\nCLI tool",
  "created_at": "2025-07-02T10:30:00Z",
  "sections": {
    "skills": "Python",
    "projects": "CLI tool"
  }
}
```

#### 400 Bad Request

The filename is not a PDF. Extraction failures instead return `Failed to extract PDF text`.

```json
{
  "detail": "Only PDF files are supported"
}
```

#### 413 Payload Too Large

File exceeds 10 MiB.

```json
{
  "detail": "File too large (max 10 MB)"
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
curl -X POST "http://localhost:8000/resume/upload" \
  -H "Cookie: session=..." \
  -F "file=@resume.pdf"
```

## Save API Key

`POST /resume/key`

Saves the user's OpenRouter API key in the database. The key is encrypted at rest using Fernet symmetric encryption with `ENCRYPTION_KEY` from the environment. The key is never returned in any response. The route checks that `api_key` is present and truthy; it does not validate the key with OpenRouter. A missing user returns 404 `User not found`.

### Request Body

```json
{
  "api_key": "sk-or-v1-..."
}
```

### Response

#### 200 OK

```json
{
  "message": "API key saved"
}
```

#### 400 Bad Request

```json
{
  "detail": "api_key is required"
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
curl -X POST "http://localhost:8000/resume/key" \
  -H "Cookie: session=..." \
  -H "Content-Type: application/json" \
  -d '{"api_key": "sk-or-v1-..."}'
```

## Check API Key Status

`GET /resume/key-status`

Checks whether an OpenRouter API key is configured. Returns two booleans: `has_key` is true if a saved user key or `OPENROUTER_API_KEY` is set; `env_configured` reflects `OPENROUTER_API_KEY` alone. It does not validate or decrypt the key. Never returns the key itself. A missing user returns 404 `User not found`.

### Response

#### 200 OK

```json
{
  "has_key": true,
  "env_configured": false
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
curl -X GET "http://localhost:8000/resume/key-status" \
  -H "Cookie: session=..."
```

## List Resumes

`GET /resume/resumes`

Returns all uploaded resumes for the authenticated user, ordered by upload date (newest first). Each entry includes the extracted text. Unlike upload, the list response has `sections: null`.

### Response

#### 200 OK

```json
[
  {
    "id": "550e8400-e29b-41d4-a716-446655440000",
    "original_filename": "resume.pdf",
    "extracted_text": "John Doe\nSoftware Engineer\nSkills\nPython\nProjects\nCLI tool",
    "created_at": "2025-07-02T10:30:00Z",
    "sections": null
  }
]
```

#### 401 Unauthorized

```json
{
  "detail": "Not authenticated"
}
```

### Example

```bash
curl -X GET "http://localhost:8000/resume/resumes" \
  -H "Cookie: session=..."
```

## Delete Resume

`DELETE /resume/resumes/{resume_id}`

Deletes one uploaded resume and its linked generations. Returns `{"message": "Resume deleted"}`. An unknown or unowned resume returns 404 `Resume not found`.

### Example

```bash
curl -X DELETE "http://localhost:8000/resume/resumes/550e8400-e29b-41d4-a716-446655440000" \
  -H "Cookie: session=..."
```
