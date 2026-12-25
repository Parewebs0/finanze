import json
from datetime import datetime
from typing import Optional

from application.ports.categorizer_connection_port import CategorizerConnectionPort
from dateutil.tz import tzlocal
from domain.categorizer import CategorizerConnection, CategorizerProvider
from infrastructure.repository.categorizer.queries import (
    CATEGORIZER_CONNECTION_KEY,
    CategorizerConnectionQueries,
)
from infrastructure.repository.db.client import DBClient


class CategorizerConnectionRepository(CategorizerConnectionPort):
    """Keeps the API key in its own row of the encrypted settings table.

    It is not a settings section, so neither the settings endpoint nor the MCP
    tools ever return it."""

    def __init__(self, client: DBClient):
        self._db_client = client

    async def get(self) -> Optional[CategorizerConnection]:
        async with self._db_client.read() as cursor:
            await cursor.execute(
                CategorizerConnectionQueries.GET, (CATEGORIZER_CONNECTION_KEY,)
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        data = json.loads(row["value"])
        return CategorizerConnection(
            provider=CategorizerProvider(data["provider"]), api_key=data["api_key"]
        )

    async def save(self, connection: CategorizerConnection):
        value = json.dumps(
            {"provider": connection.provider.value, "api_key": connection.api_key}
        )
        async with self._db_client.tx() as cursor:
            await cursor.execute(
                CategorizerConnectionQueries.UPSERT,
                (
                    CATEGORIZER_CONNECTION_KEY,
                    value,
                    datetime.now(tzlocal()).isoformat(),
                ),
            )

    async def delete(self):
        async with self._db_client.tx() as cursor:
            await cursor.execute(
                CategorizerConnectionQueries.DELETE, (CATEGORIZER_CONNECTION_KEY,)
            )
