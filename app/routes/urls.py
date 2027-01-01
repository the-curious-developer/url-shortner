from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import AwareDatetime, BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_async_session
from app.models import User
from app.repository import SQLAlchemyLinkRepository
from app.service import URLMappingService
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


class ClickCountResponse(BaseModel):
    short_code: str
    clicks: int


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


@router.get("/api/v1/url/{short_code}/clicks")
async def click_count(short_code: ShortCode, owner: Owner, service: Service) -> ClickCountResponse:
    clicks = await service.get_click_count(short_code, owner)
    return ClickCountResponse(short_code=short_code, clicks=clicks)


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
