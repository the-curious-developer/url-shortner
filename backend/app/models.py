from datetime import datetime

from fastapi_users.db import SQLAlchemyBaseUserTable
from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class User(SQLAlchemyBaseUserTable[int], Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), server_default=text("CURRENT_TIMESTAMP(6)")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6),
        server_default=text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)"),
    )


class URLMapping(Base):
    __tablename__ = "urls"
    # Serves the newest-first list of one user's links.
    __table_args__ = (Index("ix_urls_user_id_created_at", "user_id", "created_at", "short_code"),)

    # Holds a generated code (at most 11 characters) or a custom alias (at most 30).
    short_code: Mapped[str] = mapped_column(
        String(30, collation="ascii_bin"), primary_key=True
    )
    long_url: Mapped[str] = mapped_column(Text)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    is_deleted: Mapped[bool] = mapped_column(server_default=text("0"))
    expires_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))  # UTC
    created_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=6), server_default=text("CURRENT_TIMESTAMP(6)")
    )


class ClickAnalytics(Base):
    __tablename__ = "click_analytics"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    short_code: Mapped[str] = mapped_column(
        ForeignKey("urls.short_code"), index=True
    )
    clicked_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6))
    country: Mapped[str | None] = mapped_column(String(2))
    device_type: Mapped[str | None] = mapped_column(String(64))
    referrer: Mapped[str | None] = mapped_column(Text)


class IDRange(Base):
    __tablename__ = "id_ranges"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_id_ranges_singleton"),
        CheckConstraint("next_id > 0", name="ck_id_ranges_positive"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    next_id: Mapped[int] = mapped_column(BigInteger)
