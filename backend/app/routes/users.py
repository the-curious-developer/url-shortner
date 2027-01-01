from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi_users.exceptions import UserAlreadyExists
from sqlalchemy.exc import IntegrityError

from app.users import UserCreate, UserManager, UserRead, backend, fastapi_users, get_user_manager

router = APIRouter(prefix="/api/v1", tags=["users"])
router.include_router(fastapi_users.get_auth_router(backend), prefix="/auth")


@router.post("/user", response_model=UserRead, status_code=201)
async def register(
    data: UserCreate,
    request: Request,
    manager: UserManager = Depends(get_user_manager),
):
    try:
        return await manager.create(data, safe=True, request=request)
    except (UserAlreadyExists, IntegrityError) as exc:
        raise HTTPException(409, "Email already registered") from exc
