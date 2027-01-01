# Production project: how the app works

The app in `backend/app/` is the production-style version of the design in the [README](README.md). It keeps the service, repository and code generator layers, and replaces in-memory storage with MySQL, Redis, RabbitMQ and a Celery worker. The React website that uses it is in `frontend/`.

**Deployment:** locally, everything runs with Docker Compose. Production will run on **Kubernetes**, with one Uvicorn process per API pod and no Gunicorn. The Kubernetes manifests are not written yet.

## Startup and shutdown

[`app/main.py`](backend/app/main.py) creates the FastAPI app and attaches the routes, error handlers and request logging. Its `lifespan` function runs around the life of each worker process.

- **At startup** it sets up logging, the Redis client, the code generator and the click publisher task.
- **At shutdown** it waits briefly for queued clicks, stops the publisher and closes the Redis and database connections.

Redis, RabbitMQ, MySQL and the Celery worker run in their own containers.

## Redirect flow

1. `GET /{short_code}` looks in Redis first.
2. On a miss, it reads MySQL, skipping deleted and expired links, and caches the result.
3. It queues the click and returns a `302` redirect.

If Redis is down or slow (over 20 ms), the app reads MySQL instead.

## Click flow

1. The redirect puts the click into an in-memory `asyncio.Queue` and returns without waiting.
2. The publisher, an asyncio task, takes clicks from that queue and sends each one to RabbitMQ as a Celery task. Sending blocks on the network, so it runs in a separate thread.
3. The Celery worker saves clicks to MySQL in batches of 1,000, or every 10 seconds.

The queue holds 1,000 clicks. New clicks are dropped when it is full, and queued clicks are lost if the process crashes, or if they cannot be sent within 3 seconds at shutdown. A click that fails to send to RabbitMQ is logged and not retried.

## The event loop

The app uses Python's `asyncio`. An **event loop** is a scheduler running on a single thread. It runs one task at a time, such as one request's handler.

1. A task runs Python code until it reaches an `await` that has to wait, for example on MySQL or Redis.
2. The task pauses and gives control back to the loop.
3. The loop runs another task that is ready.
4. When the awaited result arrives, the loop resumes the first task where it stopped.

Many requests can therefore be in progress at once, while only one of them runs Python code at any instant.

**The loop never interrupts a task.** It can switch only when a task gives up control. Long calculations or blocking calls hold up every other request, so this app moves them to separate threads:

- password hashing at signup and login
- sending click tasks to Celery

## Main thread and worker threads

Each Uvicorn process has one **main thread**, which runs the event loop. A few blocking jobs run on **worker threads** in the same process. They come from Python thread pools, not from Uvicorn, and the operating system schedules them.

| Job | Worker threads |
|---|---|
| Sending a click to Celery | Python's default pool, used through `asyncio.to_thread` |
| Password hashing | A separate pool of at most 2 threads |

The loop hands a job to a worker thread and carries on with other tasks. When the job finishes, the waiting task resumes on the main thread.

## Click publisher

`ClickPublisher` in [`app/analytics.py`](backend/app/analytics.py) connects the redirect to Celery.

- `publish()` adds a click to an in-memory queue of up to 1,000 without waiting. It drops the click if the queue is full.
- `run()` loops for as long as the app runs. It waits for a click, then sends it to RabbitMQ with `await asyncio.to_thread(record_clicks.delay, event)`.

`publish()` and `run()` run on the main thread. Only the send to RabbitMQ runs on a worker thread.

The publisher is one shared object. `run()` is started once per process with `asyncio.create_task()` and sends one click at a time.

## Click worker

This code in [`app/celery_app.py`](backend/app/celery_app.py) runs in the Celery worker, on the reading side of the queue. The API only sends the tasks, one message per click.

**`record_clicks`** is the Celery task. `record_clicks.delay(event)` sends a message to RabbitMQ; it does not run the function in the API.

| Setting | Meaning |
|---|---|
| `base=ClickBatch` | Collect many messages and handle them as one batch |
| `flush_every=1000` | Process the batch when 1,000 messages are waiting |
| `flush_interval=10` | Or every 10 seconds, even with fewer than 1,000 |
| `acks_late=True` | Acknowledge after the work, not on receipt |

`worker_prefetch_multiplier` is also 1,000. It limits how many unacknowledged messages the worker can hold, so it must be at least the batch size.

The worker receives messages as they arrive and holds them in a buffer. A **flush** processes that buffer:

1. `record_clicks` works out each click's device type and builds the rows.
2. It inserts all rows into MySQL in one bulk insert.

The task is a synchronous function, so it calls the async insert with `asyncio.run()`.

**`ClickBatch`** builds on `Batches` from the `celery-batches` library and overrides `flush`:

- **Success:** it acknowledges the messages, and RabbitMQ removes them.
- **Failure:** it rejects them with `requeue=True`, and RabbitMQ delivers them again, to this or another worker.

A click can be saved twice if the worker stops after the insert but before the acknowledgement. A batch that always fails is retried without limit.

To run the app, see [Run the FastAPI app](README.md#run-the-fastapi-app). Before deploying, follow the [production deployment checklist](PRODUCTION.md).

## APIs

Interactive docs are at http://127.0.0.1:8000/docs while the backend is running.

1. Register with `POST /api/v1/user` using JSON fields `email`, `password` (8–256 characters) and optional `name`.
2. Log in with `POST /api/v1/auth/login` using form fields `username` (your email) and `password`. The access token lasts one hour.
3. Send `Authorization: Bearer <access_token>` with `POST /api/v1/url` and a JSON body such as `{"long_url":"https://example.com"}`. The long URL must use `https`, have a hostname and be at most 2048 characters. The response contains `short_url`. You can also send `alias`, a name of your own for the link, and `expires_at`, a future time with a timezone such as `2030-01-31T18:00:00Z`. An alias is 4–30 letters, digits, `-` or `_`. One with 7 or more characters needs a `-` or `_`, and reserved names such as `docs` are rejected.
4. Visit the short URL for a 302 redirect. Use the same bearer token with `PATCH` or `PUT /api/v1/url/{short_code}` to change the destination, or `DELETE /api/v1/url/{short_code}` to soft-delete the link.
5. Get a link's click count with `GET /api/v1/url/{short_code}/clicks`, using the owner's token. New clicks can take about 10 seconds to appear. Deleted and expired links keep their count. Add `?page=1` to also get each click's time, country, device type and referrer, 10 per page and newest first. `time_zone` names the zone of the times, which is `UTC`.
6. List your links with `GET /api/v1/url?page=1`, 10 per page and newest first. The response has `items` (each with its click count), `page`, `page_size`, `total` and `total_clicks`. Add `include_deleted=true` to include soft-deleted links.
7. Log out with `POST /api/v1/auth/logout`. The token is not revoked, so it stays valid until it expires.

The worker flushes clicks after 1,000 events or 10 seconds. A trusted gateway can supply a two-letter `X-Country-Code` header. Without it, country is empty. Redis entries expire after 3 days, or sooner when the link itself expires. A failed cache invalidation can leave a stale redirect until expiry.

## Design Decisions

### Redis cache TTL: 3 days (revised after discussion)

**Decision:** The final TTL for a cached redirect is **3 days**, replacing the earlier value of 30 seconds. A link that expires sooner is cached only until its own expiry.

**Rationale:**

- The application removes the Redis entry whenever a link is updated or deleted, after the database write succeeds. Freshness therefore does not depend mainly on the TTL.
- A 30-second TTL sent repeat visits back to MySQL far more often than necessary in a read-heavy system.
- The TTL clears out links that are no longer read. LRU eviction remains the limit when Redis memory is full.

**Accepted risk:** If removing the entry fails, or a concurrent read caches the old value just after an update, Redis can serve the old destination, including that of a deleted link, for **up to 3 days**. This is longer than the brief staleness described in the HLD. A failed removal is logged as an **error** with the short code, so the fault can be investigated and fixed. The concurrent-read case does not fail, so it is not logged. Alerting on these errors is not yet set up.

## Knowledge Points

General concepts that came up while discussing the project.

**Python**

- Plain Python runs your code line by line on one thread, so a slow call makes everything after it wait.
- The GIL lets only one thread run Python code at a time. A thread waiting on the network or a database releases it, so threads still help with blocking calls.

**asyncio**

- An event loop runs on one thread. It can switch to another task only when the running task has to wait at an `await`.
- Calling an `async` function without `await` does not run it. It returns a coroutine object, and Python warns if it is never awaited.
- `await` is allowed only inside an `async` function.
- `asyncio.run()` lets a synchronous function run an async function and wait until it finishes. It raises an error if an event loop is already running in that thread.

**Servers**

- A web server such as Nginx accepts HTTP requests, serves static files and forwards other requests. It can also balance load.
- An application server such as Uvicorn runs your application code and produces the response.

**Storage**

- MySQL in Docker keeps its data in a Docker volume. On a Mac, it can grow only up to Docker's disk size limit.
- With standard RDS for MySQL you pay for the storage you allocate. Storage autoscaling can increase it up to a limit you set.

**Pydantic**

Pydantic is a separate library that FastAPI is built on and installs with it. This project uses it for three things:

- **Validating requests:** it checks incoming data against the declared types, converts values where it safely can and raises an error otherwise.
- **Loading settings:** `pydantic-settings` reads values, including secrets, from environment variables or the `.env` file, validates them and provides them to the code. Kubernetes secrets passed as environment variables are read the same way.
- **Hiding secrets:** a field declared as `SecretStr` prints as asterisks. The real value is returned only by `get_secret_value()`.

## To do

- [ ] Deploy using Kubernetes.
- [ ] Integrate AWS CloudWatch Logs.
