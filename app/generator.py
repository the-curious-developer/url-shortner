import asyncio
import string
from abc import ABC, abstractmethod

from sqlalchemy import select

from app.database import session_factory
from app.models import IDRange


class ShortCodeGenerator(ABC):
    @abstractmethod
    async def generate_unique_code(self) -> str:
        pass


class ShortCodeGeneratorBase62(ShortCodeGenerator):
    ALPHABET = string.digits + string.ascii_letters
    BLOCK_SIZE = 1000

    def __init__(self):
        self.lock = asyncio.Lock()
        self.counter = 0
        self.end = 0

    @classmethod
    def _generate_base_62_string(cls, num: int) -> str:
        result = ""
        while num > 0:
            remainder = num % 62
            result = cls.ALPHABET[remainder] + result
            num = num // 62
        return result

    async def _lease_block(self) -> int:
        async with session_factory.begin() as session:
            row = await session.scalar(
                select(IDRange).where(IDRange.id == 1).with_for_update()
            )
            if row is None:
                raise RuntimeError("Missing ID range. Apply the database migration.")
            start = row.next_id
            row.next_id += self.BLOCK_SIZE
        return start

    async def generate_unique_code(self) -> str:
        async with self.lock:
            if self.counter == self.end:
                self.counter = await self._lease_block()
                self.end = self.counter + self.BLOCK_SIZE
            code = self._generate_base_62_string(self.counter)
            self.counter += 1
            return code
