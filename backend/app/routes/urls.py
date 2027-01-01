from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import AwareDatetime, BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_async_session
from app.models import User
from app.repository import SQLAlchemyLinkRepository
from app.service import PAGE_SIZE, URLMappingService
from app.users import current_user

router = APIRouter(tags=["urls"])
ShortCode = Annotated[str, Path(pattern=r"^[0-9a-zA-Z_-]{1,30}$")]
Session = Annotated[AsyncSession, Depends(get_async_session)]


class URLInput(BaseModel):
    long_url: str  # Checked by the service.


class CreateURLInput(URLInput):
    alias: str | None = None
    expires_at: AwareDatetime | None = None


class URLResponse(BaseModel):
    short_url: str


class Click(BaseModel):
    clicked_at: datetime
    country: str | None
    device_type: str | None
    referrer: str | None


class ClickCountResponse(BaseModel):
    short_code: str
    clicks: int  # All clicks of the link.
    # Present only when a page is asked for.
    page: int | None = None
    page_size: int | None = None
    items: list[Click] | None = None
    time_zone: str | None = None  # The zone of every clicked_at.


class LinkSummary(BaseModel):
    short_code: str
    short_url: str
    long_url: str
    created_at: datetime
    expires_at: datetime | None
    is_deleted: bool
    clicks: int


class LinkPage(BaseModel):
    items: list[LinkSummary]
    page: int
    page_size: int
    total: int  # Links across all pages.
    total_clicks: int


def as_utc(value: datetime | None) -> datetime | None:
    """Mark a time read from MySQL, which stores UTC without a zone."""
    return None if value is None else value.replace(tzinfo=timezone.utc)


async def get_service(request: Request, session: Session) -> URLMappingService:
    state = request.app.state
    return URLMappingService(
        SQLAlchemyLinkRepository(session), state.generator, state.cache, state.publisher
    )


async def get_owner_id(
    user: Annotated[User, Depends(current_user)], session: Session
) -> int:
    # Release the authentication read before a generator needs a second session.
    owner_id = user.id
    await session.commit()
    return owner_id


Service = Annotated[URLMappingService, Depends(get_service)]
Owner = Annotated[int, Depends(get_owner_id)]


@router.post("/api/v1/url", status_code=201)
async def create(data: CreateURLInput, request: Request, owner: Owner, service: Service) -> URLResponse:
    code = await service.create(data.long_url, owner, data.alias, data.expires_at)
    return URLResponse(short_url=str(request.url_for("redirect", short_code=code)))


@router.get("/api/v1/url")
async def list_links(
    request: Request,
    owner: Owner,
    service: Service,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    include_deleted: bool = False,
) -> LinkPage:
    # The user comes from the token, so nobody can list another user's links.
    links, total, total_clicks = await service.list_links(owner, page, include_deleted)
    items = [
        LinkSummary(
            short_code=link.short_code,
            short_url=str(request.url_for("redirect", short_code=link.short_code)),
            long_url=link.long_url,
            created_at=as_utc(link.created_at),
            expires_at=as_utc(link.expires_at),
            is_deleted=link.is_deleted,
            clicks=clicks,
        )
        for link, clicks in links
    ]
    return LinkPage(
        items=items, page=page, page_size=PAGE_SIZE, total=total, total_clicks=total_clicks
    )


@router.put("/api/v1/url/{short_code}")
@router.patch("/api/v1/url/{short_code}")
async def update(
    short_code: ShortCode, data: URLInput, owner: Owner, service: Service
) -> URLInput:
    await service.update(short_code, owner, data.long_url)
    return data


@router.delete("/api/v1/url/{short_code}", status_code=204)
async def delete(short_code: ShortCode, owner: Owner, service: Service) -> Response:
    await service.delete(short_code, owner)
    return Response(status_code=204)


@router.get("/api/v1/url/{short_code}/clicks", response_model_exclude_unset=True)
async def click_count(
    short_code: ShortCode,
    owner: Owner,
    service: Service,
    page: Annotated[int | None, Query(ge=1, le=1_000_000)] = None,
) -> ClickCountResponse:
    if page is None:
        total = await service.get_click_count(short_code, owner)
        return ClickCountResponse(short_code=short_code, clicks=total)
    total, clicks = await service.list_clicks(short_code, owner, page)
    items = [
        Click(
            clicked_at=as_utc(click.clicked_at),
            country=click.country,
            device_type=click.device_type,
            referrer=click.referrer,
        )
        for click in clicks
    ]
    return ClickCountResponse(
        short_code=short_code, clicks=total, page=page, page_size=PAGE_SIZE, items=items,
        time_zone="UTC",
    )


@router.get("/{short_code}", status_code=302, response_class=RedirectResponse)
async def redirect(short_code: ShortCode, request: Request, service: Service) -> RedirectResponse:
    country = request.headers.get("x-country-code", "")
    if len(country) != 2 or not country.isascii() or not country.isalpha():
        country = ""
    metadata = {
        "clicked_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
        "country": country.upper() or None,
        "user_agent": request.headers.get("user-agent", "")[:512],
        "referrer": request.headers.get("referer", "")[:2048] or None,
    }
    url = await service.get(short_code, metadata)
    return RedirectResponse(url, status_code=302, headers={"Cache-Control": "no-store"})
