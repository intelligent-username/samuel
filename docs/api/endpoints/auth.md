# Auth

Endpoints for GitHub OAuth login, session management, and logout.

## Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/auth/login` | Get the GitHub OAuth authorization URL |
| `GET` | `/auth/callback` | Handle OAuth callback, exchange code for token, set session |
| `GET` | `/auth/me` | Return the authenticated user's profile |
| `POST` | `/auth/logout` | Clear the session cookie |

## Get Authorization URL

`GET /auth/login`

Initiates GitHub OAuth by returning a URL to redirect the user to. Sets an HTTP-only, `SameSite=Lax` `oauth_state` cookie for 10 minutes. This cookie does not use the `SECURE_COOKIE` setting.

### Response

#### 200 OK

```json
{
  "authorization_url": "https://github.com/login/oauth/authorize?client_id=...&redirect_uri=http://localhost:3000/auth/callback&scope=read:user public_repo&state=..."
}
```

### Example

```bash
curl -c cookies.txt -X GET "http://localhost:8000/auth/login"
```

## Handle OAuth Callback

`GET /auth/callback`

Completes the OAuth flow. Validates the state against the cookie from the same login request, exchanges the code, fetches the profile, upserts the user, and sets a signed seven-day session cookie. The frontend forwards both parameters with credentials; missing parameters redirect it to login.

### Query Parameters

| Parameter | Type | Required | Description |
| :--- | :--- | :--- | :--- |
| `code` | string | Yes | Authorization code from GitHub |
| `state` | string | Yes | CSRF token from the initial login request |

### Response

#### 200 OK

```json
{
  "message": "authenticated",
  "user": {
    "id": "550e8400-e29b-41d4-a716-446655440000",
    "github_id": 12345678,
    "github_username": "johndoe",
    "created_at": "2025-01-15T10:30:00Z"
  }
}
```

#### 400 Bad Request

State mismatch or missing access token in the exchange response. Missing query parameters return 422. Upstream HTTP or transport failures are not converted to this 400 response.

```json
{
  "detail": "State mismatch — possible CSRF"
}
```

### Example

```bash
curl -b cookies.txt -c cookies.txt -X GET "http://localhost:8000/auth/callback?code=abc123&state=def456"
```

Replace the example code and state with values from GitHub after authorizing the URL returned by the login request that saved `cookies.txt`.

## Get Current User

`GET /auth/me`

Returns the authenticated user's profile. Requires a valid `session` cookie. Returns 404 with `User not found` if the signed user no longer exists.

### Response

#### 200 OK

```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "github_id": 12345678,
  "github_username": "johndoe",
  "created_at": "2025-01-15T10:30:00Z"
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
curl -b cookies.txt -X GET "http://localhost:8000/auth/me"
```

## Logout

`POST /auth/logout`

Clears the `session` cookie without invalidating the signed token server-side. No session or request body is required.

### Response

#### 200 OK

```json
{
  "message": "logged out"
}
```

### Example

```bash
curl -b cookies.txt -c cookies.txt -X POST "http://localhost:8000/auth/logout"
```
