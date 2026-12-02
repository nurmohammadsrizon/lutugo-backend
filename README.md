# LutuGo Backend

Production-grade FastAPI and MongoDB backend for the LutuGo work marketplace.

## Requirements

- Python 3.12+
- MongoDB 7+
- Redis 7+
- Docker with Docker Compose

## Local setup

```bash
cp .env.example .env
# Before any `docker compose` command, set MINIO_ROOT_PASSWORD in .env to a unique
# value generated with `openssl rand -hex 32`.
python -m venv venv
venv/bin/pip install -e .
docker compose up -d redis
venv/bin/uvicorn server:app --reload --host 127.0.0.1 --port 8000
```

Redis is required by the API for OTP and rate limiting. If you run the API without
Docker, install and start Redis 7 locally, then set `REDIS_URL` in `.env`
(default: `redis://localhost:6379/0`). The app intentionally fails startup if Redis
is unavailable; it does not fall back to process-local storage.
On API startup, the bundled category and Bangladesh location reference data is
seeded idempotently, so a new or cleared database is repopulated automatically.
New accounts must verify their email before signing in. Email is sent using SMTP
in every environment; development responses also include the code for testing.
Configure `SMTP_HOST`, `SMTP_PORT` (STARTTLS, usually 587), `SMTP_USERNAME`,
`SMTP_PASSWORD`, `MAIL_FROM`, and optionally `MAIL_FROM_NAME` (defaults to
`LutuGO`). For Gmail, use `smtp.gmail.com` and an app-specific password.
Browser sessions use a short-lived access token and a rotating HttpOnly refresh
cookie with a fixed 30-day maximum lifetime from sign-in. For a frontend hosted
on a separate site, configure `REFRESH_COOKIE_SAMESITE=none`,
`REFRESH_COOKIE_SECURE=true`, and the exact frontend origin in `CORS_ORIGINS`.

Use Docker for the complete local stack:

```bash
mkdir -p uploads
docker compose up --build
```

The local Compose stack binds its API and MinIO ports to loopback; MongoDB and
Redis are only reachable by other Compose services. Do not expose this development
stack directly to the internet.

Uploaded profile photos and personal documents are stored in `backend/uploads/<user-id>`
and persisted by the Docker bind mount. The selected worker profile photo is public;
personal documents remain private and require authentication. The API accepts images
up to 5 MB and PDF/image documents up to 10 MB. Docker Compose runs as UID/GID 1000 by
default; set `LUTUGO_UID` and `LUTUGO_GID` to match the owner of `backend/uploads` if
your host uses different IDs.

Run the ARQ worker in a separate terminal for scheduled account deletion:

```bash
venv/bin/arq app.workers.WorkerSettings
```

Authenticated users can export their account data at `GET /api/v1/users/me/export`
and request deletion at `POST /api/v1/users/me/deletion`. Deletion is delayed by
30 days and requires the background worker to be running; the account is disabled
immediately, while its user-owned uploads and records are purged after the grace
period.
Production file uploads require a reachable ClamAV daemon; configure
`CLAMAV_HOST`, `CLAMAV_PORT`, and `CLAMAV_TIMEOUT_SECONDS`. Upload scanning fails
closed when the scanner cannot be reached.

## Marketplace API

The authenticated marketplace supports worker gigs and client job posts:

- `POST/GET /api/v1/gigs`, `GET /api/v1/gigs/{gig_id}`, `PATCH /api/v1/gigs/{gig_id}`
- `POST/GET /api/v1/jobs`, `GET /api/v1/jobs/{job_id}`, `PATCH /api/v1/jobs/{job_id}`
- `POST /api/v1/jobs/{job_id}/proposals`, plus proposal listing, withdrawal, and client decisions
- `POST /api/v1/gigs/{gig_id}/orders` and order delivery/completion/cancellation
- `POST/GET /api/v1/orders/{order_id}/messages` for participant-only polling
- Order disputes and administrator review under `/api/v1/admin/disputes`

Trust and engagement features include:

- `POST /api/v1/orders/{order_id}/reviews`; public review lists and aggregate ratings
- `POST/GET /api/v1/users/me/favorites/gigs` and `DELETE` to remove saved gigs
- `POST /api/v1/reports`; moderator report queues, content hiding, and admin restoration
- `GET /api/v1/notifications`, `/unread-count`, and read/mark-read endpoints

Reviews can only be written by order participants after completion and payment
release. Reports and moderation decisions are audited. In-app notifications are
persisted best-effort; persistence failures are logged and do not roll back the
underlying order action.

Prices and budgets use integer Bangladeshi poisha. The order payment ledger is
provider-neutral: admin funding confirmation records a manually verified external
payment reference; it does not charge, hold, or transfer money. Configure a
regulated payment provider and settlement/webhook flow before enabling real
payments or representing the service as escrow.

Health endpoints:

- `GET /health/live`
- `GET /health/ready`

In development, OpenAPI is available at `/docs`. It is disabled in production.

## Production deployment

The production Compose file serves the frontend and API behind Caddy, which
obtains and renews HTTPS certificates automatically. Only ports 80 and 443 are
published. Configure DNS for `PUBLIC_DOMAIN` to point to the host and allow inbound
80/443; use managed MongoDB (TLS-enabled replica set), TLS-enabled Redis, and
private HTTPS object storage. The production stack does not expose database,
cache, scanner, or API ports publicly.

Create a deployment environment file from the template and keep it outside source
control:

```bash
cp .env.production.example .env.production
```

Set the public domain, matching HTTPS CORS origin and allowed host, SMTP credentials,
and private service URLs. Generate separate `SECRET_KEY` and `DATA_ENCRYPTION_KEY`
values with independent `openssl rand -hex 32` invocations. Generate an Ed25519
pair using the commands in the template and provide both PEM values. Keep all
production secrets in a deployment secret manager where available; do not reuse
development keys. MongoDB/Redis credentials in URLs must be percent-encoded.

From `backend/`, validate and start the production stack:

```bash
docker compose --env-file .env.production -f docker-compose.production.yml config
docker compose --env-file .env.production -f docker-compose.production.yml up --build -d
```

The app validates production secrets, HTTPS endpoints, MongoDB TLS, Redis TLS,
JWT key type/matching, public hosts, and CORS origins before starting. The
development `.env` is excluded from Docker build contexts and source control.
If a credential was previously exposed, revoke/rotate it at its provider; code
changes cannot revoke external credentials or purge a remote Git history.

## Tests

```bash
venv/bin/pip install pytest pytest-asyncio pytest-cov
venv/bin/pytest
venv/bin/ruff check app tests
venv/bin/mypy app
```
