# Async TTS Microservice

A production-minded Text-to-Speech API built around the **[Soprano-1.1-80M](https://huggingface.co/ekwek/Soprano-1.1-80M)** model. Accepts text, synthesises audio asynchronously via a task queue, tracks per-API-key monthly quota, and delivers results via signed webhooks — all containerised with Docker Compose.

---

## Table of Contents

1. [Architecture Overview](#1-architecture-overview)
2. [Project Structure](#2-project-structure)
3. [Quick Start](#3-quick-start)
4. [Environment Variables](#4-environment-variables)
5. [API Reference](#5-api-reference)
6. [Data Models](#6-data-models)
7. [Job Lifecycle](#7-job-lifecycle)
8. [Quota System](#8-quota-system)
9. [Webhook Delivery](#9-webhook-delivery)
10. [TTS Engine](#10-tts-engine)
11. [Storage Backend](#11-storage-backend)
12. [Web UI](#12-web-ui)
13. [Running Tests](#13-running-tests)
14. [Scaling Guide](#14-scaling-guide)
15. [Security Considerations](#15-security-considerations)
16. [Design Tradeoffs](#16-design-tradeoffs)
17. [Future Work](#17-future-work)

---

## 1. Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│  Client (curl / UI / SDK)                                       │
└───────────────────────────┬─────────────────────────────────────┘
                            │  HTTPS  X-API-Key header
                            ▼
┌─────────────────────────────────────────────────────────────────┐
│  FastAPI  (api service, port 8000)                              │
│                                                                 │
│  POST /api/v1/jobs    ──► quota check (Redis GET)               │
│                      ──► create job row (Postgres)              │
│                      ──► enqueue task (Redis broker)            │
│                      ◄── 202 Accepted + job_id                  │
│                                                                 │
│  GET  /api/v1/jobs/{id}       ──► poll status (Postgres)        │
│  GET  /api/v1/jobs/{id}/audio ──► stream WAV file               │
│  GET  /api/v1/quota           ──► usage summary (Postgres)      │
│  GET  /health                 ──► DB + Redis liveness           │
└───────────┬────────────────────────────────────────────────────-┘
            │  Redis (Celery broker + quota counters)
    ┌───────┴────────────────────┐
    ▼                            ▼
┌──────────────────┐   ┌─────────────────────┐
│  worker-tts      │   │  worker-webhook      │
│  queue=tts       │   │  queue=webhooks      │
│  concurrency=1   │   │  concurrency=4       │
│                  │   │                      │
│  1. load model   │   │  1. build payload    │
│  2. infer(text)  │   │  2. HMAC-sign        │
│  3. save WAV     │   │  3. POST to URL      │
│  4. update quota │   │  4. retry on fail    │
│  5. enqueue ──►──┼───┘  (max 10 retries,   │
│     webhook task │     exponential backoff) │
└────────┬─────────┘   └────────────┬────────┘
         │                          │
         ▼                          ▼
┌─────────────────┐       ┌──────────────────┐
│  Postgres       │       │  Client's webhook │
│  ─ api_keys     │       │  endpoint        │
│  ─ jobs         │       └──────────────────┘
│  ─ usage_periods│
└─────────────────┘
         │
         ▼
┌─────────────────┐
│  /data/audio    │  (Docker volume, shared between api + worker-tts)
│  {job_id}.wav   │
└─────────────────┘
```

### Key Design Decisions

| Decision | Rationale |
|---|---|
| **Async job queue** | Decouples HTTP response latency from inference time. TTS synthesis can take seconds; the client gets an immediate `202 Accepted`. |
| **Per-API-key quota** | Stateless, industry-standard pattern (OpenAI, Stripe). No JWT/session complexity. Each key has its own monthly character allowance. |
| **Characters as quota unit** | Countable _before_ inference starts — directly correlates to compute cost and predictable for users. |
| **Dual quota tracking (Redis + Postgres)** | Redis atomic `INCRBY` prevents double-counting under concurrent worker load. Postgres provides durability (Redis can be flushed/restarted) and a queryable audit trail. |
| **Two Celery queues** | `tts` is CPU-bound (concurrency=1 to avoid VRAM contention). `webhooks` is I/O-bound (concurrency=4 is safe). Independent scaling and independent failure domains. |
| **StorageBackend protocol** | Swap local volume for S3/GCS with zero changes to the API or task layers. |
| **HMAC-signed webhooks** | Allows receivers to verify payload authenticity without a shared session, following the GitHub/Stripe webhook model. |
| **Mock model fallback** | `_MockModel` generates silence WAV when `soprano-tts` is not installed. Enables full integration testing without the ML dependency. |

---

## 2. Project Structure

```
tts-project/
├── app/
│   ├── main.py              # FastAPI app factory, middleware, router mounting
│   ├── config.py            # Pydantic-settings configuration (reads .env)
│   ├── db.py                # SQLAlchemy async engine + session factory
│   ├── dependencies.py      # FastAPI dependency injectors (get_db, get_api_key)
│   ├── celery_app.py        # Celery application, queue config, worker signals
│   ├── tts_engine.py        # Soprano model singleton + MockModel fallback
│   ├── storage.py           # StorageBackend protocol + LocalStorage implementation
│   ├── seed.py              # CLI helper to create API keys
│   │
│   ├── models/              # SQLAlchemy ORM models
│   │   ├── api_key.py       # APIKey: id, key_hash, key_raw, name, chars_limit
│   │   ├── job.py           # Job + JobStatus enum (8 states)
│   │   └── usage.py         # UsagePeriod: monthly character + request counters
│   │
│   ├── repositories/        # Data access layer (thin wrappers over SQLAlchemy)
│   │   ├── job_repo.py      # create, get_by_id, update_status
│   │   └── quota_repo.py    # get_usage, upsert_usage
│   │
│   ├── schemas/             # Pydantic request / response models
│   │   ├── auth.py          # LoginRequest, LoginResponse
│   │   ├── job.py           # CreateJobRequest, CreateJobResponse, JobResponse
│   │   └── quota.py         # QuotaResponse, PurchaseResponse
│   │
│   ├── services/            # Business logic layer
│   │   ├── job_service.py   # create_job()
│   │   └── quota_service.py # check_quota, increment_usage_redis (async + sync)
│   │
│   ├── routers/             # FastAPI route handlers
│   │   ├── auth.py          # POST /api/v1/auth/login
│   │   ├── jobs.py          # POST/GET /api/v1/jobs, GET /api/v1/jobs/{id}/audio
│   │   ├── quota.py         # GET/POST /api/v1/quota
│   │   └── health.py        # GET /health
│   │
│   └── tasks/               # Celery async tasks
│       ├── tts.py           # synthesize_speech (queue=tts)
│       └── webhook.py       # deliver_webhook (queue=webhooks)
│
├── migrations/
│   ├── env.py               # Alembic environment (async engine)
│   ├── script.py.mako       # Migration file template
│   └── versions/
│       ├── 001_initial.py                        # api_keys, jobs, usage_periods tables
│       └── 002_add_key_raw_and_username_unique.py # key_raw column, unique name constraint
│
├── tests/
│   ├── conftest.py          # Fixtures: mock_db_session, api_key, async client
│   ├── test_api_jobs.py     # Integration tests for job endpoints
│   ├── test_quota.py        # Unit tests for quota service
│   └── test_tasks.py        # Unit tests for synthesize_speech + deliver_webhook tasks
│
├── ui/
│   ├── index.html           # Dashboard (submit job, poll status, quota, health)
│   └── login.html           # Username-based login / account creation
│
├── Dockerfile               # Python 3.11-slim, installs requirements
├── docker-compose.yml       # postgres, redis, api, worker-tts, worker-webhook, flower
├── alembic.ini              # Alembic config (points to migrations/)
├── pytest.ini               # asyncio_mode = auto
├── requirements.txt         # Pinned Python dependencies
├── .env.example             # Template for all required environment variables
└── .gitignore
```

---

## 3. Quick Start

### Prerequisites

- Docker ≥ 24 with the Compose plugin (`docker compose version`)

### Start all services

```bash
# 1. Clone and enter the project
git clone <repo-url> tts-project && cd tts-project

# 2. Copy the example env file and set a strong WEBHOOK_SECRET
cp .env.example .env
# Edit .env — at minimum change WEBHOOK_SECRET to a random string

# 3. Build and start all services
docker compose up --build
```

After startup, the following services are available:

| Service | URL | Description |
|---|---|---|
| REST API | http://localhost:8000 | Main application |
| Interactive docs | http://localhost:8000/docs | Swagger UI (try endpoints live) |
| ReDoc | http://localhost:8000/redoc | Alternative API docs |
| Web UI | http://localhost:8000/ui | Browser dashboard |
| Flower | http://localhost:5555 | Celery task monitor |

### Create your first API key

```bash
docker compose exec api python -c "from app.seed import create_key; create_key()"
```

The command prints a key like `tts_xxxxxxxxxxxxxxxx`. Copy it — you will pass it as the `X-API-Key` header on every request.

### Submit your first job

```bash
# Submit a TTS job
curl -s -X POST http://localhost:8000/api/v1/jobs \
  -H "X-API-Key: <your-key>" \
  -H "Content-Type: application/json" \
  -d '{"text": "Hello, world!"}' | jq

# Poll status (replace <job_id> with the value returned above)
curl -s http://localhost:8000/api/v1/jobs/<job_id> \
  -H "X-API-Key: <your-key>" | jq

# Download the audio once status = "completed"
curl http://localhost:8000/api/v1/jobs/<job_id>/audio \
  -H "X-API-Key: <your-key>" \
  -o hello.wav
```

> **Note:** New API keys start with `chars_limit: 0`. Call the purchase endpoint to add quota before submitting jobs (see [Purchase quota](#purchase-quota)).

---

## 4. Environment Variables

All variables are read from `.env` (or the process environment). Defaults shown below match the Docker Compose network.

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://tts:tts@postgres:5432/tts` | Async Postgres URL (used by FastAPI) |
| `SYNC_DATABASE_URL` | `postgresql+psycopg2://tts:tts@postgres:5432/tts` | Sync Postgres URL (used by Celery workers) |
| `REDIS_URL` | `redis://redis:6379/0` | Redis URL (Celery broker + quota counters) |
| `WEBHOOK_SECRET` | `change-me-to-a-secure-random-string` | HMAC-SHA256 signing secret for webhooks. **Must be changed in production.** |
| `API_AUDIO_DIR` | `/data/audio` | Directory where synthesised WAV files are stored |
| `LOG_LEVEL` | `INFO` | Python logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |

---

## 5. API Reference

All endpoints (except `/health`) require the header:

```
X-API-Key: <your-key>
```

The interactive Swagger UI at `/docs` allows you to try every endpoint directly in the browser with your key.

---

### Authentication

#### Login / Create Account

```
POST /api/v1/auth/login
```

Creates a user and API key if the username does not exist; returns the existing key if it does.

**Request body:**

```json
{ "username": "alice" }
```

**Response `200 OK`:**

```json
{
  "api_key": "tts_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
  "username": "alice",
  "chars_limit": 0
}
```

---

### Jobs

#### Submit a TTS Job

```
POST /api/v1/jobs
```

Validates quota, creates a job record, and enqueues the synthesis task. Returns immediately.

**Request body:**

| Field | Type | Required | Description |
|---|---|---|---|
| `text` | string | Yes | Text to synthesise. Up to 5 000 characters. |
| `webhook_url` | string (URL) | No | If provided, a signed POST will be delivered after synthesis. |

```json
{
  "text": "The quick brown fox jumps over the lazy dog.",
  "webhook_url": "https://webhook.site/your-unique-id"
}
```

**Response `202 Accepted`:**

```json
{
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "queued",
  "char_count": 44,
  "message": "Job submitted successfully"
}
```

**Error responses:**

| Status | Condition |
|---|---|
| `401 Unauthorized` | Missing or invalid `X-API-Key` |
| `402 Payment Required` | Monthly character quota exceeded |
| `422 Unprocessable Entity` | Validation error (e.g. empty text) |

---

#### Get Job Status

```
GET /api/v1/jobs/{job_id}
```

Returns the current state of a job. Poll this endpoint until `status` reaches a terminal state.

**Response `200 OK`:**

```json
{
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "completed",
  "char_count": 44,
  "audio_url": "/api/v1/jobs/550e8400-e29b-41d4-a716-446655440000/audio",
  "duration_seconds": 2.83,
  "error_message": null,
  "created_at": "2026-03-15T10:00:00Z",
  "started_at": "2026-03-15T10:00:01Z",
  "completed_at": "2026-03-15T10:00:03Z"
}
```

`audio_url` is populated once `status` is `completed`, `webhook_pending`, or `webhook_delivered`.

**Possible status values:**

| Status | Meaning |
|---|---|
| `pending` | Created, not yet sent to the queue |
| `queued` | Accepted by the Celery broker |
| `processing` | Worker has started inference |
| `completed` | Audio ready, no webhook configured |
| `failed` | Inference error (check `error_message`) |
| `webhook_pending` | Audio ready, webhook delivery in progress |
| `webhook_delivered` | Webhook successfully delivered |
| `webhook_failed` | Webhook delivery failed after all retries |

---

#### Download Audio

```
GET /api/v1/jobs/{job_id}/audio
```

Streams the synthesised WAV file. Returns `404` if the job has not completed yet.

**Response:** `audio/wav` binary stream.

```bash
curl http://localhost:8000/api/v1/jobs/<job_id>/audio \
  -H "X-API-Key: <key>" \
  -o output.wav
```

---

### Quota

#### Get Current Usage

```
GET /api/v1/quota
```

Returns usage for the current calendar month.

**Response `200 OK`:**

```json
{
  "chars_used": 1024,
  "chars_limit": 100000,
  "chars_remaining": 98976,
  "requests_count": 12,
  "period_start": "2026-03-01",
  "period_end": "2026-03-31"
}
```

#### Purchase Quota

```
POST /api/v1/quota/purchase
```

Adds 100 000 characters to the key's monthly limit (mock — no real payment processing).

**Response `200 OK`:**

```json
{
  "chars_added": 100000,
  "new_limit": 100000,
  "amount_charged": 20.0
}
```

Calling this endpoint multiple times stacks — two calls give a 200 000 character limit.

---

### Health

#### Liveness Check

```
GET /health
```

No API key required. Returns the connectivity status of Postgres and Redis.

**Response `200 OK`:**

```json
{
  "status": "ok",
  "db": "ok",
  "redis": "ok"
}
```

Returns `503 Service Unavailable` if either dependency is unreachable.

---

## 6. Data Models

### `api_keys` table

| Column | Type | Description |
|---|---|---|
| `id` | UUID (PK) | Primary key |
| `key_hash` | VARCHAR(64) | SHA-256 hash of the raw API key (used for lookups) |
| `key_raw` | VARCHAR(255) | Plain-text key shown to the user once at creation |
| `name` | VARCHAR(255) | Username, unique |
| `chars_limit` | INTEGER | Monthly character allowance |
| `is_active` | BOOLEAN | Revocation flag |
| `created_at` | TIMESTAMPTZ | Creation timestamp |

> **Security note:** Only `key_hash` is used for authentication. The `key_raw` column stores the plain-text key for display purposes after creation, mirroring the user experience of services like GitHub PATs.

---

### `jobs` table

| Column | Type | Description |
|---|---|---|
| `id` | UUID (PK) | Job identifier (returned to client) |
| `api_key_id` | UUID (FK → api_keys) | Owning API key |
| `text` | TEXT | Input text |
| `char_count` | INTEGER | `len(text)` — used for quota accounting |
| `status` | ENUM (JobStatus) | Current lifecycle state |
| `celery_task_id` | VARCHAR(255) | Celery task ID for correlation |
| `audio_path` | VARCHAR(1024) | Absolute path to the WAV file on disk |
| `duration_seconds` | FLOAT | Measured audio duration |
| `webhook_url` | VARCHAR(2048) | Optional delivery URL |
| `webhook_retries` | INTEGER | Number of delivery attempts made |
| `error_message` | TEXT | Populated on `failed` or `webhook_failed` |
| `created_at` | TIMESTAMPTZ | Submission time (indexed) |
| `started_at` | TIMESTAMPTZ | When the worker began inference |
| `completed_at` | TIMESTAMPTZ | When synthesis finished |

---

### `usage_periods` table

| Column | Type | Description |
|---|---|---|
| `id` | UUID (PK) | Primary key |
| `api_key_id` | UUID (FK → api_keys) | Owning API key |
| `period_start` | DATE | First day of the month (unique per api_key_id) |
| `chars_used` | INTEGER | Cumulative characters synthesised this month |
| `requests_count` | INTEGER | Cumulative successful requests this month |
| `updated_at` | TIMESTAMPTZ | Last update time |

**Unique constraint:** `(api_key_id, period_start)` — one row per key per month.

---

## 7. Job Lifecycle

```
                         POST /api/v1/jobs
                               │
                               ▼
                          [ pending ]   ← created in DB
                               │
                    enqueued to Celery broker
                               │
                               ▼
                          [ queued ]    ← acknowledged by worker
                               │
                      worker begins inference
                               │
                               ▼
                        [ processing ]
                               │
                    ┌──────────┴──────────┐
                 success                failure
                    │                     │
                    ▼                     ▼
           webhook_url set?          [ failed ]
             ┌────┴────┐
            yes        no
             │          │
             ▼          ▼
    [ webhook_pending ] [ completed ]
             │
    deliver_webhook task dispatched
             │
      ┌──────┴──────┐
   success       failure (after 10 retries)
      │               │
      ▼               ▼
[ webhook_delivered ] [ webhook_failed ]
```

**Terminal states:** `completed`, `failed`, `webhook_delivered`, `webhook_failed`

Audio is accessible via `GET /api/v1/jobs/{id}/audio` in states: `completed`, `webhook_pending`, `webhook_delivered`.

---

## 8. Quota System

The quota system tracks usage in two complementary stores.

### How it works

**On job submission (API layer):**

1. Read the current month's counter from Redis: `GET quota:{api_key_id}:{YYYY-MM}`
2. If `used + char_count > limit` → reject with `402 Payment Required`
3. Otherwise create the job and enqueue it

**After successful synthesis (worker):**

1. Atomically increment the Redis counter:
   ```
   INCRBY quota:{api_key_id}:{YYYY-MM} <char_count>
   EXPIRE quota:{api_key_id}:{YYYY-MM} <seconds_until_month_end>
   ```
2. Upsert the Postgres row:
   ```sql
   INSERT INTO usage_periods (id, api_key_id, period_start, chars_used, requests_count, updated_at)
   VALUES (gen_random_uuid(), :api_key_id, :period_start, :chars, 1, now())
   ON CONFLICT (api_key_id, period_start) DO UPDATE
   SET chars_used      = usage_periods.chars_used + :chars,
       requests_count  = usage_periods.requests_count + 1,
       updated_at      = now()
   ```

### Why two stores?

| Property | Redis | Postgres |
|---|---|---|
| Read latency | < 1 ms | ~5–10 ms |
| Write atomicity | `INCRBY` is atomic | `ON CONFLICT DO UPDATE` is atomic |
| Durability | Volatile (can be flushed) | Durable (WAL) |
| Auditability | No history | Full monthly history |

The quota _check_ uses Redis (fast path in the hot API loop). The Postgres record serves as the authoritative source of truth for billing, reporting, and recovery after a Redis flush.

### Quota key format

```
quota:{uuid}:{YYYY-MM}
```

Example: `quota:00000000-0000-0000-0000-000000000001:2026-03`

The TTL is set to the number of seconds remaining in the current month, so counters expire automatically at month rollover.

---

## 9. Webhook Delivery

### Delivery flow

When a job completes and a `webhook_url` was provided:

1. A `deliver_webhook` Celery task is dispatched to the `webhooks` queue
2. The task builds a JSON payload:
   ```json
   {
     "job_id": "550e8400-...",
     "status": "webhook_pending",
     "audio_url": "/api/v1/jobs/550e8400-.../audio",
     "char_count": 44,
     "duration_seconds": 2.83,
     "timestamp": "2026-03-15T10:00:03Z"
   }
   ```
3. The payload is signed with HMAC-SHA256 (see below)
4. A `POST` is made to the client's URL with these headers:
   - `Content-Type: application/json`
   - `X-Webhook-Signature: sha256=<hex-digest>`
   - `X-Webhook-Timestamp: <ISO-8601 UTC>`
   - `X-Webhook-Id: <job_id>`

### Retry policy

| Parameter | Value |
|---|---|
| Max retries | 10 |
| Backoff | Exponential with jitter |
| Max backoff interval | 600 seconds (10 minutes) |
| Timeout per attempt | 30 seconds |

After all retries are exhausted the job status is set to `webhook_failed`.

Delivery is **idempotent**: if the task is retried after a successful delivery (e.g. due to a network timeout _after_ the server received the request), the second attempt detects the `webhook_delivered` status and exits without re-posting.

### Verifying signatures on your server

The message to sign is `{timestamp}.{job_id}.{compact_json_payload}`.

```python
import hashlib, hmac, json

def verify_webhook(
    raw_body: bytes,
    timestamp: str,          # from X-Webhook-Timestamp header
    job_id: str,             # from X-Webhook-Id header
    signature_header: str,   # from X-Webhook-Signature header (e.g. "sha256=abc...")
    secret: str,             # your WEBHOOK_SECRET
) -> bool:
    message = f"{timestamp}.{job_id}.{raw_body.decode()}"
    expected = "sha256=" + hmac.new(
        secret.encode(), message.encode(), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header)
```

> Use `hmac.compare_digest` to prevent timing attacks.

---

## 10. TTS Engine

The engine is in `app/tts_engine.py`. It follows a **lazy singleton** pattern: the model is loaded once on the first call to `infer()` and reused for all subsequent requests within the same worker process.

### Model loading

```python
# Pseudo-code — actual implementation in app/tts_engine.py
def get_model():
    global _model
    if _model is None:
        try:
            from soprano import SopranoTTS
            _model = SopranoTTS(backend="auto", device="auto")
        except ImportError:
            _model = _MockModel()   # fallback for dev/test
    return _model
```

`device="auto"` picks CUDA if available, otherwise CPU.

### Output normalisation

The `infer(text)` function handles all output formats the Soprano model may return:

| Return type | Handling |
|---|---|
| `bytes` | Returned directly |
| `numpy.ndarray` | Converted to WAV via `soundfile.write` at 32 kHz |
| `torch.Tensor` | Squeezed, moved to CPU, then converted via `soundfile.write` |
| File-like object | `.read()` called |

### Mock model

When `soprano-tts` is not installed (e.g. in the test environment), `_MockModel` generates a valid silence WAV. Duration scales with text length (~50 ms per character) so downstream duration calculations remain realistic.

### Celery pre-load signal

`app/celery_app.py` calls `get_model()` in the `worker_process_init` signal so the model is loaded _before_ the first task arrives, avoiding the cold-start latency on the first real job.

---

## 11. Storage Backend

Audio files are managed through a `StorageBackend` protocol defined in `app/storage.py`:

```python
class StorageBackend(Protocol):
    def save(self, job_id: str, audio_bytes: bytes) -> str: ...
    def get_path(self, job_id: str) -> str: ...
```

The default implementation is `LocalStorage`, which writes files to `{API_AUDIO_DIR}/{job_id}.wav`.

### Swapping to S3

To use S3 (or any other backend), implement the protocol and update `get_storage()`:

```python
class S3Storage:
    def __init__(self, bucket: str):
        self.bucket = bucket
        self.client = boto3.client("s3")

    def save(self, job_id: str, audio_bytes: bytes) -> str:
        key = f"audio/{job_id}.wav"
        self.client.put_object(Bucket=self.bucket, Key=key, Body=audio_bytes)
        return f"s3://{self.bucket}/{key}"

    def get_path(self, job_id: str) -> str:
        return f"s3://{self.bucket}/audio/{job_id}.wav"
```

No changes to the API router or Celery task are needed.

> **Multi-node note:** `LocalStorage` requires the `audio_data` Docker volume to be mounted on both the `api` service and `worker-tts`. For multiple hosts, switch to S3 and update the audio endpoint to redirect to a pre-signed URL.

---

## 12. Web UI

A zero-dependency browser dashboard is served at `http://localhost:8000/ui` (`ui/index.html`). No build step — plain HTML/CSS/JS delivered as static files by FastAPI.

### Login (`/ui/login.html`)

Enter a username to create an account or retrieve your existing API key. The key is stored in `localStorage` and sent as `X-API-Key` on every subsequent request.

### Dashboard (`/ui/index.html`)

| Card | Description |
|---|---|
| **Authentication** | Displays the active API key from `localStorage`. |
| **Submit Job** | Text input with live character counter (max 5 000). Optional webhook URL field. Click Submit to create a job. |
| **Job Status** | Appears after submission. Shows status badge, job ID, character count, and audio duration. Polls every 2 seconds until a terminal state is reached, then embeds an `<audio>` player for immediate playback. |
| **Monthly Quota** | Progress bar (chars used / limit), request count, and reset date. Includes a **Buy 100 000 tokens — $20** button for mock quota top-ups. |
| **Health** | Live DB and Redis status indicators, refreshed every 30 seconds. |

---

## 13. Running Tests

The test suite uses `pytest-asyncio` with `asyncio_mode = auto` (configured in `pytest.ini`).

### Inside Docker (recommended)

```bash
docker compose exec api pytest tests/ -v
```

### Locally

```bash
pip install -r requirements.txt
pytest tests/ -v
```

### Test structure

| File | What it tests |
|---|---|
| `tests/conftest.py` | Shared fixtures: `mock_db_session`, `api_key`, async `client` with dependency overrides |
| `tests/test_api_jobs.py` | Job submission, status retrieval, audio download (happy path + error cases) |
| `tests/test_quota.py` | `check_quota` under, at, and over limit; `increment_usage_redis` |
| `tests/test_tasks.py` | `synthesize_speech` success + idempotency; `deliver_webhook` success + already-delivered guard |

### How mocking works

The `client` fixture overrides FastAPI's dependency injection:

```python
app.dependency_overrides[get_db]      = override_get_db       # returns AsyncMock(spec=AsyncSession)
app.dependency_overrides[get_api_key] = override_get_api_key  # returns a pre-built APIKey object
```

This means no real database or Redis instance is needed to run the test suite.

---

## 14. Scaling Guide

### Scale TTS workers

Each `worker-tts` process holds the Soprano model in memory. Use one concurrency slot per process to avoid VRAM contention:

```bash
# Add a second TTS worker process
docker compose up --scale worker-tts=2
```

For GPU-based deployments, pin each worker to a specific GPU using the `CUDA_VISIBLE_DEVICES` environment variable.

### Scale webhook workers

Webhook delivery is I/O-bound. Each worker process can handle many concurrent deliveries:

```bash
docker compose up --scale worker-webhook=4
```

### Horizontal API scaling

The FastAPI service is stateless — scale it behind a load balancer:

```bash
docker compose up --scale api=3
```

Ensure the `audio_data` volume (or S3 bucket) is accessible from all API replicas so audio downloads work regardless of which pod handles the request.

### Queue depth monitoring

Flower (http://localhost:5555) shows live queue depths and task failure rates. Integrate with Prometheus via `celery-exporter` for production alerting.

### Recommended production setup

```
Internet ──► Load Balancer (nginx / AWS ALB)
                 │
         ┌───────┴───────┐
         ▼               ▼
      api (x3)        api (x3)   (stateless, auto-scale)
         │
      Redis Cluster               (HA, RDB + AOF persistence)
         │
      Celery workers
      ├── worker-tts (x N, 1 concurrency per GPU)
      └── worker-webhook (x M, concurrency 8–16)
         │
      Postgres (RDS / Cloud SQL)  (managed, with read replica for reporting)
         │
      S3 / GCS                    (object storage for audio files)
```

---

## 15. Security Considerations

### API key storage

- The raw key is shown once at creation and stored in `key_raw` for reference.
- Only the SHA-256 hash (`key_hash`) is used for authentication lookups.
- Compromise of the database does not reveal usable keys.

### Webhook signature verification

- HMAC-SHA256 with a shared `WEBHOOK_SECRET` binds the signature to the specific payload and timestamp.
- `hmac.compare_digest` is used for constant-time comparison to prevent timing attacks.
- **Always verify signatures on your webhook receiver** before trusting the payload.

### Input validation

- `text` length is validated by Pydantic before the quota check runs.
- `webhook_url` is validated as a URL type by Pydantic.
- Quota enforcement happens synchronously in the API before any worker resources are consumed.

### CORS

- The API currently allows all origins (`allow_origins=["*"]`). Restrict to known origins in production:
  ```python
  allow_origins=["https://your-frontend.example.com"]
  ```

### Network isolation

- In production, Postgres and Redis should not be exposed to the public internet.
- Use Docker network policies or cloud VPC security groups to restrict access to internal services.

### Secret rotation

- Rotate `WEBHOOK_SECRET` by updating the environment variable and redeploying. In-flight webhook tasks will use the new secret on retry.
- API keys can be revoked by setting `is_active = False` in the database.

---

## 16. Design Tradeoffs

| Tradeoff | Decision | Alternative |
|---|---|---|
| **Async vs synchronous inference** | Fully async queue. Client polls or receives webhook. Adds latency for very short texts. | Add `POST /api/v1/synthesize` synchronous endpoint for sub-second use cases (streaming TTS). |
| **Local file storage** | Works in a single-node Docker environment. Breaks on multi-node without a shared volume. | Swap `LocalStorage` for S3/GCS — requires only implementing the `StorageBackend` protocol. |
| **Celery + Redis** | Simple, battle-tested, first-class Python support. | NATS JetStream or Kafka for higher throughput (>10k msgs/s) or exactly-once semantics. |
| **Character-based quota** | Easy to count pre-synthesis. Slightly unfair for languages with long words vs. short tokens. | Token-based (BPE tokens) or audio-second-based quota (more accurate but requires completing inference first). |
| **Sync DB session in workers** | `_get_sync_session()` creates a new engine per task. Simpler but not connection-pool-efficient. | Share a module-level sync engine with a connection pool across task invocations. |
| **CORS open to all origins** | Convenient for development and public APIs. | Restrict to specific origins in production for defence in depth. |
| **No real-time status push** | Client polls `GET /jobs/{id}`. Simple. Doubles API load for long-running jobs. | Use Server-Sent Events (SSE) or WebSocket to push status updates as they happen. |

---

## 17. Future Work

- **Streaming TTS endpoint** — synchronous `POST /synthesize` that returns audio as a streaming response for latency-sensitive paths
- **S3 storage adapter** — implement `StorageBackend` for object storage, enabling multi-node deployments
- **Real payment integration** — replace the mock `quota/purchase` endpoint with Stripe Checkout
- **Rate limiting** — per-key request-per-minute throttling (e.g. via `slowapi`) in addition to monthly quota
- **Admin API** — endpoints for listing keys, revoking access, and viewing usage across all keys
- **Prometheus metrics** — expose job counts, queue depth, inference latency, and webhook success rate
- **GPU auto-scaling** — trigger new `worker-tts` instances when the `tts` queue depth exceeds a threshold
- **Webhook event types** — `job.completed`, `job.failed`, `webhook.failed` as distinct event types in the payload
- **Audio caching** — deduplicate synthesis for identical input text (hash-keyed cache in Redis or S3)
