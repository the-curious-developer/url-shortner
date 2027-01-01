"""Celery app and the worker task that saves clicks."""

import asyncio
from datetime import datetime

from celery import Celery
from celery_batches import Batches, SimpleRequest
from celery_batches.trace import apply_batches_task
from kombu import Connection
from sqlalchemy import insert
from sqlalchemy.pool import NullPool
from user_agents import parse

from app.config import Settings
from app.database import create_database_engine
from app.models import ClickAnalytics

settings = Settings()
broker = Connection(
    hostname=settings.rabbitmq_host,
    port=settings.rabbitmq_port,
    userid=settings.rabbitmq_default_user,
    password=settings.rabbitmq_default_pass.get_secret_value(),
    transport="amqp",
)
celery = Celery("shortener", broker=broker.as_uri(include_password=True))
CLICK_BATCH_SIZE = 1000

celery.conf.update(
    # The worker must be able to hold a whole batch of unacknowledged messages.
    worker_prefetch_multiplier=CLICK_BATCH_SIZE,
    task_ignore_result=True,
    task_publish_retry=False,
    broker_connection_timeout=2,
    # RabbitMQ 4.4 rejects Celery's default transient, non-exclusive internal queues.
    control_queue_exclusive=True,
    event_queue_exclusive=True,
    broker_transport_options={"confirm_publish": True, "read_timeout": 2, "write_timeout": 2},
)


class ClickBatch(Batches):
    # celery-batches 0.11 returns None on task errors. Only acknowledge a
    # successful commit, and explicitly requeue failures in the parent.
    def flush(self, requests):
        def complete(success):
            for request in requests:
                if success is True:
                    request.acknowledge()
                else:
                    request.reject(requeue=True)

        batch = [SimpleRequest.from_request(request) for request in requests]
        return self._pool.apply_async(
            apply_batches_task,
            (self, (batch,), 0, None),
            callback=complete,
            error_callback=complete,
        )


async def insert_clicks(rows: list[dict]) -> None:
    # Each Celery invocation owns its event loop and database connection.
    engine = create_database_engine(poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(insert(ClickAnalytics), rows)
    finally:
        await engine.dispose()


# The name predates this module. Keeping it lets already queued messages still run.
@celery.task(
    name="app.analytics.record_clicks",
    base=ClickBatch,
    flush_every=CLICK_BATCH_SIZE,
    flush_interval=10,
    acks_late=True,
)
def record_clicks(requests) -> bool:
    rows = []
    for request in requests:
        event = request.args[0]
        agent = parse(event["user_agent"])
        if agent.is_tablet:
            device = "tablet"
        elif agent.is_mobile:
            device = "mobile"
        elif agent.is_pc:
            device = "desktop"
        else:
            device = "other"
        rows.append({
            "short_code": event["short_code"],
            "clicked_at": datetime.fromisoformat(event["clicked_at"]),
            "country": event["country"],
            "device_type": device,
            "referrer": event["referrer"],
        })
    asyncio.run(insert_clicks(rows))
    return True
