# Authentication

Samuel uses GitHub OAuth for authentication. The backend manages sessions with HTTP-only cookies. Login, callback, and logout do not require a session; `/auth/me` does.

## How It Works

The backend returns a GitHub authorization URL. The frontend redirects the browser, then forwards the callback code and state to the backend. The backend exchanges the code, creates or updates a local user, and sets a `session` cookie. Frontend API requests use `credentials: "include"`.

## OAuth Flow

1. On page load, the frontend calls `GET /auth/me` and `GET /auth/login`. An authenticated user is sent to the dashboard.
2. `GET /auth/login` returns the authorization URL before the user clicks "Login with GitHub".
3. The backend generates a random state value, sets it as an `oauth_state` cookie (HTTP-only, 10-minute expiry), and returns a GitHub authorization URL.
4. On click, the frontend replaces the URL's `redirect_uri` with the current frontend origin plus `/auth/callback`, then redirects to GitHub.
5. GitHub prompts the user to authorize the application with the `read:user` and `public_repo` scopes.
6. GitHub redirects the browser to the frontend callback, for example `http://localhost:3000/auth/callback?code=xxx&state=yyy`.
7. The frontend forwards the `code` and `state` parameters to `GET /auth/callback`, including the same `oauth_state` cookie from the login request.
8. The backend validates the `state` parameter against the `oauth_state` cookie to prevent CSRF attacks. If they do not match, it returns a 400 error.
9. The backend exchanges the `code` for a GitHub access token via `https://github.com/login/oauth/access_token`.
10. The backend fetches the user's GitHub profile via the REST API and upserts a record in the database.
11. On success, the backend clears the `oauth_state` cookie and sets a `session` cookie (HTTP-only, 7-day expiry, `SameSite=Lax`).
12. The frontend redirects to the dashboard. Missing callback parameters redirect to login; callback failures redirect to `/?error=auth_failed`.

## Session Cookie

The `session` cookie contains a signed, timestamped user ID and is HTTP-only with `SameSite=Lax`. The frontend includes it using `credentials: "include"`; its EventSource uses `withCredentials`. Protected endpoints reject missing, invalid, or expired sessions with 401. `/auth/me` returns 404 if the signed user no longer exists.

Session signing uses `SESSION_SECRET`; tokens are accepted for at most seven days. Stored GitHub and OpenRouter tokens use Fernet with a key derived by SHA-256 from `ENCRYPTION_KEY`. Generate it with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Replace both development defaults with distinct secrets. `SECURE_COOKIE=true` sets the session cookie's Secure flag; it does not set Secure on `oauth_state`.

## Logout

`POST /auth/logout` clears the `session` cookie. No server-side session store is invalidated. The frontend should redirect to the login page after calling this endpoint.

## State Parameter and CSRF Protection

The `state` parameter prevents CSRF attacks on the OAuth callback. The backend generates a cryptographically random token, stores it in the `oauth_state` cookie, and validates it when the callback arrives. The cookie expires after 10 minutes. If the state validation fails, the callback returns a 400 error with no session created.

## Required GitHub Scopes

| Scope | Purpose |
| :--- | :--- |
| `read:user` | Read the user's GitHub profile (username and ID) |
| `public_repo` | Read the user's public repositories for project matching |
