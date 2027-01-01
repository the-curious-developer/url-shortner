import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from app.analytics import ClickPublisher
from app.cache import LinkCache
from app.exceptions import (
    AliasTakenError,
    InvalidAliasError,
    InvalidExpiryError,
    InvalidURLError,
    URLNotFoundError,
)
from app.generator import ShortCodeGenerator
from app.models import ClickAnalytics, URLMapping
from app.repository import LinkRepository

CACHE_TTL_MS = 3 * 24 * 60 * 60 * 1000  # 3 days
MAX_URL_LENGTH = 2048
PAGE_SIZE = 10
# Names used by routes, or kept free for them.
RESERVED_ALIASES = {"api", "admin", "health", "login", "docs", "redoc"}


def utc_now() -> datetime:
    """Current UTC time without a timezone, matching how MySQL stores it."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def validate_url(url: str) -> None:
    if len(url) > MAX_URL_LENGTH:
        raise InvalidURLError(f"URL must be at most {MAX_URL_LENGTH} characters")
    # urlsplit silently drops tabs and newlines, so check the raw text first.
    if " " in url or not url.isprintable():
        raise InvalidURLError("URL must not contain spaces or control characters")
    try:
        parts = urlsplit(url)
        parts.port  # Raises ValueError for a port that is not a valid number.
    except ValueError as exc:
        raise InvalidURLError("URL is not valid") from exc
    if parts.scheme != "https":
        raise InvalidURLError("URL must use https")
    if not parts.hostname:
        raise InvalidURLError("URL must have a hostname")


def validate_alias(alias: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,30}", alias):
        raise InvalidAliasError("Alias must be 4-30 letters, digits, '-' or '_'")
    # Generated codes are letters and digits, at least 7 long.
    if re.fullmatch(r"[A-Za-z0-9]{7,}", alias):
        raise InvalidAliasError("An alias of 7 or more characters needs a '-' or '_'")
    if alias.lower() in RESERVED_ALIASES:
        raise InvalidAliasError("Alias is reserved")


class URLMappingService:
    def __init__(
        self,
        repository: LinkRepository,
        generator: ShortCodeGenerator,
        cache: LinkCache,
        publisher: ClickPublisher,
    ):
        self.repository = repository
        self.generator = generator
        self.cache = cache
        self.publisher = publisher

    async def create(
        self,
        long_url: str,
        owner_id: int,
        alias: str | None = None,
        expires_at: datetime | None = None,
    ) -> str:
        validate_url(long_url)
        if expires_at is not None:
            try:
                expires_at = expires_at.astimezone(timezone.utc).replace(tzinfo=None)
            except OverflowError as exc:
                raise InvalidExpiryError("Expiry is out of range") from exc
            if expires_at <= utc_now():
                raise InvalidExpiryError("Expiry must be in the future")
        if alias is None:
            code = await self.generator.generate_unique_code()
        else:
            validate_alias(alias)
            code = alias
        link = URLMapping(
            short_code=code, long_url=long_url, user_id=owner_id, expires_at=expires_at
        )
        if not await self.repository.create(link):
            if alias is None:
                raise RuntimeError("Generated short code already exists")
            raise AliasTakenError("Alias is already taken")
        return code

    async def get(self, short_code: str, metadata: dict) -> str:
        url = await self.cache.get(short_code)
        if url is None:
            link = await self.repository.get(short_code, utc_now())
            if link is None:
                raise URLNotFoundError
            url, expires_at = link
            ttl_ms = CACHE_TTL_MS
            if expires_at is not None:
                # A cached entry must not outlive the link.
                remaining = (expires_at - utc_now()).total_seconds()
                ttl_ms = min(ttl_ms, int(remaining * 1000))
            if ttl_ms > 0:
                await self.cache.set(short_code, url, ttl_ms)
        self.publisher.publish({"short_code": short_code, **metadata})
        return url

    async def update(self, short_code: str, owner_id: int, long_url: str) -> None:
        validate_url(long_url)
        if not await self.repository.update(short_code, owner_id, long_url):
            raise URLNotFoundError
        await self.cache.invalidate(short_code)

    async def delete(self, short_code: str, owner_id: int) -> None:
        if not await self.repository.delete(short_code, owner_id):
            raise URLNotFoundError
        await self.cache.invalidate(short_code)

    async def list_links(
        self, owner_id: int, page: int, include_deleted: bool
    ) -> tuple[list[tuple[URLMapping, int]], int, int]:
        return await self.repository.list_links(
            owner_id, include_deleted, PAGE_SIZE, (page - 1) * PAGE_SIZE
        )

    async def list_clicks(
        self, short_code: str, owner_id: int, page: int
    ) -> tuple[int, list[ClickAnalytics]]:
        # Counting first also checks that the link belongs to the owner.
        total = await self.get_click_count(short_code, owner_id)
        clicks = await self.repository.list_clicks(short_code, PAGE_SIZE, (page - 1) * PAGE_SIZE)
        return total, clicks

    async def get_click_count(self, short_code: str, owner_id: int) -> int:
        # Deleted and expired links keep their count for the owner.
        count = await self.repository.count_clicks(short_code, owner_id)
        if count is None:
            raise URLNotFoundError
        return count
