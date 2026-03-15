# Async TTS Microservice

A production-minded Text-to-Speech API built around the **Soprano-1.1-80M** model.
Accepts text, synthesises audio asynchronously, tracks per-API-key quota, and delivers
results via webhooks — all containerised with Docker Compose.

---

## Architecture Overview

```
Client ──► FastAPI (api)
              │  POST /api/v1/jobs
              │  GET  /api/v1/jobs/{id}
              │  GET  /api/v1/jobs/{id}/audio
              │  GET  /api/v1/quota
              │  GET  /health
              ▼
           Redis (broker + quota counter)
              │
    ┌─────────┴──────────┐
    ▼                    ▼
worker-tts           worker-webhook
(Celery, Q=tts)    (Celery, Q=webhooks)
    │                    │
    ▼                    ▼
 Soprano-1.1-80M    HMAC-signed POST
    │                    │
    ▼                    ▼
 /data/audio        Client's webhook URL
    │
    ▼
Postgres (jobs, api_keys, usage_periods)
```

### Key Design Decisions

| Decision | Rationale |
|---|---|
| **Per-API-key quota** | Stateless, industry-standard (OpenAI, Stripe). No JWT/session complexity. |
| **Redis + Postgres dual tracking** | Redis for sub-ms atomic `INCRBY` under concurrent load; Postgres for durability and reporting. |
| **Characters as quota unit** | Countable *before* inference starts — directly correlates to compute cost. |
| **Two Celery queues** | `tts` is CPU-bound (concurrency=1); `webhooks` is I/O-bound (concurrency=4). Independent scaling. |
| **StorageBackend protocol** | Swap local volume for S3/GCS with zero changes to API layer. |

---

## Local Setup

### Prerequisites

- Docker ≥ 24 with Docker Compose plugin

### Start all services

```bash
cp .env.example .env          # edit WEBHOOK_SECRET at minimum
docker compose up --build
```

Services:
| Service | URL |
|---|---|
| API | http://localhost:8000 |
| API docs | http://localhost:8000/docs |
| Web UI | http://localhost:8000/ui |
| Flower | http://localhost:5555 |

### Create an API key

```bash
docker compose exec api python -c "from app.seed import create_key; create_key()"
```

Copy the printed key — you'll need it for all API calls.

---

## Web UI

A single-page dashboard is served at **http://localhost:8000/ui** (`ui/index.html`).
No build step — plain HTML/CSS/JS served as a static file by FastAPI.

### Cards

| Card | What it does |
|---|---|
| **Authentication** | Paste your API key once; it is saved to `localStorage` and sent as `X-API-Key` on every request. |
| **Submit Job** | Type text (up to 5000 characters), optionally add a webhook URL, and click Submit. The character counter updates live. |
| **Job Status** | Appears after submission. Shows the status badge (`queued → processing → completed → webhook_delivered`), job ID, character count, and audio duration. Polls automatically until the job finishes, then embeds an `<audio>` player for immediate playback. |
| **Monthly Quota** | Progress bar showing characters used vs. limit for the current month, plus request count and reset date. Includes a **＋ Buy 100,000 tokens — $20** button for a mock quota top-up. |
| **Health** | Live DB and Redis status indicators, refreshed every 30 seconds. |

---

## API Reference

All endpoints require `X-API-Key: <your-key>` header.

### Submit a TTS job

```bash
curl -X POST http://localhost:8000/api/v1/jobs \
  -H "X-API-Key: <key>" \
  -H "Content-Type: application/json" \
  -d '{"text": "Hello, world!", "webhook_url": "https://webhook.site/..."}'
```

Response `202 Accepted`:
```json
{
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "queued",
  "char_count": 13,
  "message": "Job submitted successfully"
}
```

### Poll job status

```bash
curl http://localhost:8000/api/v1/jobs/<job_id> \
  -H "X-API-Key: <key>"
```

Status flow: `queued → processing → completed → webhook_delivered`

### Download audio

```bash
curl http://localhost:8000/api/v1/jobs/<job_id>/audio \
  -H "X-API-Key: <key>" \
  -o output.wav
```

### Check quota

```bash
curl http://localhost:8000/api/v1/quota \
  -H "X-API-Key: <key>"
```

Response:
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

New keys start with `chars_limit: 0`. Use the purchase endpoint to add quota.

### Purchase quota

Adds 100,000 characters to the key's monthly limit (mock — no real payment).

```bash
curl -X POST http://localhost:8000/api/v1/quota/purchase \
  -H "X-API-Key: <key>"
```

Response:
```json
{
  "chars_added": 100000,
  "new_limit": 100000,
  "amount_charged": 20.0
}
```

Each call stacks — calling it twice gives a 200,000 character limit.

---

## Quota Architecture

Characters are tracked in two stores simultaneously:

1. **Redis** — `quota:{api_key_id}:{YYYY-MM}` counter.
   Atomic `INCRBY` ensures no double-counting under concurrent worker load.
   TTL is set to seconds remaining in the current month.

2. **Postgres** — `usage_periods` table with `INSERT ... ON CONFLICT DO UPDATE`.
   Provides durability (Redis can be flushed) and a queryable audit trail.

The quota *check* (`GET` on Redis) happens synchronously in the API before enqueueing,
so over-quota requests are rejected immediately without consuming a worker slot.

---

## Webhook Delivery

When a `webhook_url` is provided, after synthesis completes the service:

1. Builds a JSON payload with job details
2. Signs it with HMAC-SHA256 using `WEBHOOK_SECRET`
3. POSTs to your URL with headers:
   - `X-Webhook-Signature: sha256=<sig>`
   - `X-Webhook-Timestamp: <ISO-8601>`
   - `X-Webhook-Id: <job_id>`
4. Retries up to 10× with exponential backoff (max 600s) on failure

Verify signatures server-side:
```python
import hashlib, hmac, json

def verify(payload_bytes, timestamp, job_id, signature, secret):
    msg = f"{timestamp}.{job_id}.{payload_bytes.decode()}"
    expected = "sha256=" + hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
```

---

## Running Tests

```bash
docker compose exec api pytest tests/ -v
```

Or locally (requires Python 3.11 + dependencies):
```bash
pip install -r requirements.txt
pytest tests/ -v
```

---

## Scaling Notes

- Scale TTS workers: `docker compose up --scale worker-tts=2`
  (keep concurrency=1 per worker since Soprano loads into VRAM)
- Scale webhook workers: `docker compose up --scale worker-webhook=4`
  (I/O-bound, high concurrency is safe)
- Swap `LocalStorage` for S3: implement the `StorageBackend` protocol and inject it

---

## Tradeoffs

- **No real-time streaming**: Fully async queue pattern adds latency for very short texts.
  Acceptable for batch/background workloads; add a `/synthesize` sync endpoint for latency-sensitive paths.
- **Local audio storage**: Works in a single-node Docker environment. For multi-node, swap `LocalStorage` for S3/GCS.
- **Celery + Redis**: Simple and battle-tested. For higher throughput, consider NATS JetStream or Kafka.
