from application.ports.categorizer_connection_port import CategorizerConnectionPort
from domain.categorizer import (
    CategorizerAssignment,
    CategorizerConnection,
    CategorizerPayment,
    CategorizerProvider,
    CategorizerStatus,
)
from infrastructure.categorizer.jev_client import JevCategorizerClient, key_hint

MAX_PAYMENTS = 200


class CategorizerNotConnected(Exception):
    pass


class CategorizerService:
    def __init__(
        self, connection_port: CategorizerConnectionPort, client: JevCategorizerClient
    ):
        self._connection_port = connection_port
        self._client = client

    async def status(self) -> CategorizerStatus:
        connection = await self._connection_port.get()
        if connection is None:
            return CategorizerStatus(connected=False)
        return CategorizerStatus(
            connected=True,
            provider=connection.provider,
            key_hint=key_hint(connection.api_key),
        )

    async def connect(
        self, provider: CategorizerProvider, api_key: str
    ) -> CategorizerStatus:
        connection = CategorizerConnection(provider=provider, api_key=api_key.strip())
        await self._client.verify(connection)
        await self._connection_port.save(connection)
        return CategorizerStatus(
            connected=True,
            provider=connection.provider,
            key_hint=key_hint(connection.api_key),
        )

    async def disconnect(self) -> None:
        await self._connection_port.delete()

    async def categorize(
        self, payments: list[CategorizerPayment], context_notes: str | None = None
    ) -> list[CategorizerAssignment]:
        if len(payments) > MAX_PAYMENTS:
            raise ValueError(f"At most {MAX_PAYMENTS} payments can be categorized")
        if any(not payment.id.strip() for payment in payments):
            raise ValueError("Each payment needs an id")
        connection = await self._connection_port.get()
        if connection is None:
            raise CategorizerNotConnected()
        return await self._client.categorize(connection, payments, context_notes)
