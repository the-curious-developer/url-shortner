"""Publishes clicks from the API to Celery without delaying the redirect."""

import asyncio
import logging

from app.celery_app import record_clicks

logger = logging.getLogger(__name__)


class ClickPublisher:
    def __init__(self):
        self.queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=1000)

    def publish(self, event: dict) -> None:
        try:
            self.queue.put_nowait(event)
        except asyncio.QueueFull:
            logger.warning("Click queue full, dropping event")

    async def run(self) -> None:
        while True:
            event = await self.queue.get()
            try:
                await asyncio.to_thread(record_clicks.delay, event)
            except Exception:
                logger.exception("Click publishing failed")
            finally:
                self.queue.task_done()
