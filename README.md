# ApplicationFlow — Project Specification

## Overview
ApplicationFlow is a full-stack application that automatically identifies internship recruiting emails, tracks application progress, and visualizes recruiting outcomes through Sankey diagrams.

## Core Features

1. Email Integration
   - Authenticate with Google OAuth.
   - Retrieve emails through the Gmail API.
   - Support read-only access.

2. Email Classification
   - Identify internship-related emails.
   - Extract company, position, and recruiting event.
   - Classify emails into predefined event categories.
   - Support confidence scoring and manual verification.

3. Application Management
   - Group related emails into individual applications.
   - Maintain application event histories.
   - Track current application statuses.
   - Support manual corrections.

4. Analytics
   - Generate Sankey diagrams showing application progression.
   - Calculate application-to-interview and interview-to-offer conversion rates.
   - Filter analytics by company, date, and application status.

## Technical Stack
- React + TypeScript
- Python + Flask
- SQLite for the single-user MVP; PostgreSQL may be adopted if future expansion requires it
- SQLAlchemy
- Gmail API
- LLM structured extraction
- Chart.js / Sankey visualization

## Initial MVP
The initial MVP should:
1. Connect to Gmail.
2. Retrieve relevant emails.
3. Classify recruiting-related emails.
4. Associate emails with applications.
5. Display application statuses and history.
6. Generate a Sankey diagram.

## Engineering Priorities
- Reliable email classification.
- Idempotent email processing.
- Secure OAuth token handling.
- Well-tested backend services.
- Clear separation of business logic and API routes.
- Human verification for uncertain classifications.

## Local development

### Google Cloud OAuth setup

Phase 2 uses a backend web-server OAuth flow. Before connecting a mailbox:

1. Create or select a Google Cloud project and enable the Gmail API.
2. In Google Auth Platform, set up the app branding/contact information, choose the **External** audience, keep the app in **Testing**, and add your Google account as a test user.
3. Configure the requested scopes as `openid`, `https://www.googleapis.com/auth/userinfo.email`, and `https://www.googleapis.com/auth/gmail.readonly`. Do not add Gmail write scopes.
4. Create an OAuth client with type **Web application** and register this exact local redirect URI: `http://127.0.0.1:5000/api/auth/google/callback`.
5. Copy [.env.example](./.env.example) to `.env` in the repository root and fill in the OAuth client ID and secret locally. Do not commit `.env` or put these values in `VITE_*` variables.

`FRONTEND_URL` is the frontend origin used after the backend OAuth callback. Its local default is `http://127.0.0.1:5173`; the callback redirects there with `google_oauth=connected` or a sanitized error reason. Use `127.0.0.1` consistently for the frontend and OAuth flow so the browser session cookie is sent to the callback.

The Gmail read-only scope is classified by Google as restricted. External production use may require OAuth verification and a security assessment depending on the data handling. The local Testing setup is for development only; revisit Google's current policies before sharing or publishing the application.

### Prerequisites

- Python 3.11 or newer
- Node.js 20.19+ or 22.12+
- npm
- SQLite for database and migration work; the API liveness check does not require a database connection

On macOS with Apple Silicon, application classification uses the optional MLX-LM
runtime. The tested version is `mlx-lm==0.32.2`, pinned in
[requirements-mlx.txt](./backend/requirements-mlx.txt). Install it from the
`backend/` directory with the virtual environment active:

```bash
python -m pip install -r requirements-mlx.txt
```

This optional dependency is not needed to start the backend, but is required to
classify messages. See the [MLX runtime notes](./backend/evaluation/README.md#application-runtime).

### Start the backend

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
set -a
source ../.env
set +a
python -m alembic upgrade head
OAUTHLIB_INSECURE_TRANSPORT=1 python -m flask --app app run --debug
```

The `OAUTHLIB_INSECURE_TRANSPORT=1` override is only for local OAuth over the
loopback HTTP URLs above. Do not set it in production; deployments must use
HTTPS. The backend listens on `http://127.0.0.1:5000`. Check
`http://127.0.0.1:5000/api/health`; a healthy process returns
`{"status":"ok"}`.

### Start the frontend

In a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open `http://127.0.0.1:5173`. Its `/api` development proxy forwards requests to the Flask server, so the frontend health indicator exercises the backend without separate CORS configuration.

### Database configuration

The backend uses SQLAlchemy and Alembic with SQLite for the single-user MVP. The example `.env` uses `sqlite+pysqlite:///./applicationflow.sqlite`; when running backend or migration commands, run them from `backend/` so the database file is created there. Apply schema changes with `python -m alembic upgrade head` before starting Flask. Sync scans the requested date range in seven-day windows and reports metadata/classification coverage separately. The sync status includes aggregate performance details for Gmail requests, reused metadata, prefiltering, classifier prompt/output token counts and phase timings, reported peak model memory, and retry backoff; these metrics never include message IDs or content. Cancellation stops at a safe checkpoint and keeps work already saved. The review queue contains only messages identified by the recruiting-keyword filter; it does not imply every message in the lookback was classified. SQLite foreign-key enforcement is enabled by the application. The local database file is ignored by Git and may contain sensitive application metadata and encrypted OAuth tokens, so protect it and its backups. SQLite serializes writes and does not provide row-level `SELECT ... FOR UPDATE` locking; keep the MVP deployment to one application instance and test overlapping synchronization behavior. If expansion requires PostgreSQL, plan and validate a data migration rather than only changing `DATABASE_URL`. Starting Flask and checking `/api/health` do not require a database connection.

Generate `FLASK_SECRET_KEY` and `GOOGLE_TOKEN_ENCRYPTION_KEY` locally, keep them distinct, and store them only in the ignored `.env` file. For example, use Python's `secrets.token_urlsafe(32)` for the Flask key and `cryptography.fernet.Fernet.generate_key()` for the token encryption key. Do not paste generated values into source files, commits, or chat.

### Checks

Run backend tests from `backend/` with the virtual environment active:

```bash
python -m pytest
```

Run frontend component tests from `frontend/`:

```bash
npm test
```

Run the frontend type-check and production build from `frontend/`:

```bash
npm run build
```
