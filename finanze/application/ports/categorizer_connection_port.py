import abc
from typing import Optional

from domain.categorizer import CategorizerConnection


class CategorizerConnectionPort(metaclass=abc.ABCMeta):
    @abc.abstractmethod
    async def get(self) -> Optional[CategorizerConnection]:
        raise NotImplementedError

    @abc.abstractmethod
    async def save(self, connection: CategorizerConnection):
        raise NotImplementedError

    @abc.abstractmethod
    async def delete(self):
        raise NotImplementedError
