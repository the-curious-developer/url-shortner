# Production project: how the app works

The app in `backend/app/` is the production-style version of the design above. It keeps the service, repository and code generator layers, and replaces in-memory storage with MySQL, Redis, RabbitMQ and a Celery worker.

## Startup and shutdown

[`app/main.py`](backend/app/main.py) creates the FastAPI app and attaches the routes, error handlers and request logging. Its `lifespan` function runs around the life of each worker process.

- **At startup** it sets up logging, the Redis client, the code generator and the click publisher task.
- **At shutdown** it waits briefly for queued clicks, stops the publisher and closes the Redis and database connections.

Redis, RabbitMQ, MySQL and the Celery worker run in their own containers.

## Click flow

1. The redirect puts the click into an in-memory `asyncio.Queue` and returns without waiting.
2. The publisher, an asyncio task, takes clicks from that queue and sends each one to RabbitMQ as a Celery task. Sending blocks on the network, so it runs in a separate thread.
3. The Celery worker saves clicks to MySQL in batches of 1,000, or every 10 seconds.

The queue holds 1,000 clicks. New clicks are dropped when it is full, and queued clicks are lost if the process crashes.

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
| `flush_interval=10` | Or every 10 seconds, even with fewer than 100 |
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

## To do

- [ ] Deploy using Kubernetes.
- [ ] Integrate AWS CloudWatch Logs.

To run the app, see [Run the FastAPI app](README.md#run-the-fastapi-app). Before deploying, follow the [production deployment checklist](PRODUCTION.md).
