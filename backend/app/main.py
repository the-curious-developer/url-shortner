import asyncio
import logging
import time
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from app.analytics import ClickPublisher
from app.cache import LinkCache
from app.config import Settings
from app.database import engine
from app.exceptions import (
    AliasTakenError,
    InvalidAliasError,
    InvalidExpiryError,
    InvalidURLError,
    URLNotFoundError,
)
from app.generator import ShortCodeGeneratorBase62
from app.logging_config import configure_logging
from app.routes import urls, users


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings()
    configure_logging(settings)
    redis = Redis.from_url(
        settings.redis_url.get_secret_value(),
        decode_responses=True,
        socket_connect_timeout=0.02,
        socket_timeout=0.02,
        retry=Retry(NoBackoff(), 0),
    )
    app.state.cache = LinkCache(redis)
    app.state.generator = ShortCodeGeneratorBase62()
    app.state.publisher = ClickPublisher()
    task = asyncio.create_task(app.state.publisher.run())
    try:
        yield
    finally:
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(app.state.publisher.queue.join(), timeout=3)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await redis.aclose()
        await engine.dispose()


app = FastAPI(title="URL Shortener", lifespan=lifespan)
logger = logging.getLogger(__name__)


@app.middleware("http")
async def log_request(request: Request, call_next) -> Response:
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        logger.info(
            "request completed",
            extra={
                "request_fields": {
                    "method": request.method,
                    "route": getattr(route, "path", None),
                    "status": status,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                }
            },
        )


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.exception_handler(URLNotFoundError)
async def url_not_found(request: Request, exc: URLNotFoundError) -> JSONResponse:
    return JSONResponse({"detail": "URL not found"}, status_code=404)


@app.exception_handler(InvalidURLError)
@app.exception_handler(InvalidAliasError)
@app.exception_handler(InvalidExpiryError)
async def invalid_link_input(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=422)


@app.exception_handler(AliasTakenError)
async def alias_taken(request: Request, exc: AliasTakenError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=409)


app.include_router(users.router)
app.include_router(urls.router)
