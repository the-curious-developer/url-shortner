from abc import ABC, abstractmethod
from datetime import datetime

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ClickAnalytics, URLMapping


class LinkRepository(ABC):
    @abstractmethod
    async def get(self, short_code: str, now: datetime) -> tuple[str, datetime | None] | None:
        """Return the long URL and expiry of a link that is neither deleted nor expired."""

    @abstractmethod
    async def create(self, link: URLMapping) -> bool:
        """Save a link. Return False if its code is already taken."""

    @abstractmethod
    async def update(self, short_code: str, owner_id: int, long_url: str) -> bool:
        pass

    @abstractmethod
    async def delete(self, short_code: str, owner_id: int) -> bool:
        pass


    @abstractmethod
    async def count_clicks(self, short_code: str, owner_id: int) -> int | None:
        """Return the saved clicks of the owner's link, or None if they own no such link."""


class SQLAlchemyLinkRepository(LinkRepository):
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get(self, short_code: str, now: datetime) -> tuple[str, datetime | None] | None:
        result = await self.session.execute(
            select(URLMapping.long_url, URLMapping.expires_at).where(
                URLMapping.short_code == short_code,
                URLMapping.is_deleted.is_(False),
                or_(URLMapping.expires_at.is_(None), URLMapping.expires_at > now),
            )
        )
        row = result.first()
        return None if row is None else (row.long_url, row.expires_at)

    async def create(self, link: URLMapping) -> bool:
        self.session.add(link)
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            if exc.orig.args[0] != 1062:  # MySQL duplicate key
                raise
            return False
        return True

    async def update(self, short_code: str, owner_id: int, long_url: str) -> bool:
        result = await self.session.execute(
            update(URLMapping)
            .where(
                URLMapping.short_code == short_code,
                URLMapping.user_id == owner_id,
                URLMapping.is_deleted.is_(False),
            )
            .values(long_url=long_url)
        )
        await self.session.commit()
        return result.rowcount == 1

    async def delete(self, short_code: str, owner_id: int) -> bool:
        result = await self.session.execute(
            update(URLMapping)
            .where(URLMapping.short_code == short_code, URLMapping.user_id == owner_id)
            .values(is_deleted=True)
        )
        await self.session.commit()
        return result.rowcount == 1

    async def count_clicks(self, short_code: str, owner_id: int) -> int | None:
        return await self.session.scalar(
            select(func.count(ClickAnalytics.id))
            .select_from(URLMapping)
            .outerjoin(ClickAnalytics, ClickAnalytics.short_code == URLMapping.short_code)
            .where(URLMapping.short_code == short_code, URLMapping.user_id == owner_id)
            .group_by(URLMapping.short_code)
        )
