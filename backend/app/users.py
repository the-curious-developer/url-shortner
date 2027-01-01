import asyncio
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordRequestForm
from fastapi_users import BaseUserManager, FastAPIUsers, IntegerIDMixin, schemas
from fastapi_users.authentication import AuthenticationBackend, BearerTransport, JWTStrategy
from fastapi_users.db import SQLAlchemyUserDatabase
from fastapi_users.exceptions import UserAlreadyExists, UserNotExists
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.database import get_async_session
from app.models import User


# Argon2 takes tens of milliseconds and 64 MB per hash. Run it off the event loop,
# in a small pool that caps memory use during a burst of logins.
password_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="password")


async def run_password_work(function, *args):
    return await asyncio.get_running_loop().run_in_executor(password_executor, function, *args)


async def get_user_db(
    session: AsyncSession = Depends(get_async_session),
) -> AsyncIterator[SQLAlchemyUserDatabase]:
    yield SQLAlchemyUserDatabase(session, User)


class UserRead(schemas.BaseUser[int]):
    name: str | None


class UserCreate(schemas.BaseUserCreate):
    name: str | None = Field(default=None, max_length=255)
    password: str = Field(min_length=8, max_length=256)


class UserManager(IntegerIDMixin, BaseUserManager[User, int]):
    # create() and authenticate() mirror fastapi-users 15.0.5, which hashes passwords
    # on the event loop. Compare them with the library when upgrading it.
    async def create(
        self, user_create: UserCreate, safe: bool = False, request: Request | None = None
    ) -> User:
        await self.validate_password(user_create.password, user_create)
        if await self.user_db.get_by_email(user_create.email) is not None:
            raise UserAlreadyExists()

        values = (
            user_create.create_update_dict()
            if safe
            else user_create.create_update_dict_superuser()
        )
        values["hashed_password"] = await run_password_work(
            self.password_helper.hash, values.pop("password")
        )
        user = await self.user_db.create(values)
        await self.on_after_register(user, request)
        return user

    async def authenticate(self, credentials: OAuth2PasswordRequestForm) -> User | None:
        try:
            user = await self.get_by_email(credentials.username)
        except UserNotExists:
            # Hash anyway so response time does not reveal whether the email exists.
            await run_password_work(self.password_helper.hash, credentials.password)
            return None

        verified, new_hash = await run_password_work(
            self.password_helper.verify_and_update, credentials.password, user.hashed_password
        )
        if not verified:
            return None
        if new_hash is not None:
            await self.user_db.update(user, {"hashed_password": new_hash})
        return user


async def get_user_manager(
    user_db: SQLAlchemyUserDatabase = Depends(get_user_db),
) -> AsyncIterator[UserManager]:
    yield UserManager(user_db)


def get_jwt_strategy() -> JWTStrategy:
    return JWTStrategy(secret=Settings().jwt_secret, lifetime_seconds=3600)


backend = AuthenticationBackend(
    name="jwt",
    transport=BearerTransport(tokenUrl="/api/v1/auth/login"),
    get_strategy=get_jwt_strategy,
)
fastapi_users = FastAPIUsers[User, int](get_user_manager, [backend])
current_user = fastapi_users.current_user(active=True)
