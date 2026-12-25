import json
from datetime import datetime
from uuid import uuid4

import pytest
import pytest_asyncio
from dateutil.tz import tzlocal

from application.use_cases.categorizer import CategorizerService
from domain.categorizer import CategorizerProvider
from domain.dezimal import Dezimal
from domain.entity import Entity, EntityOrigin, EntityType
from domain.fetch_record import DataSource
from domain.global_position import ProductType
from domain.transactions import AccountTx, Transactions, TxType
from infrastructure.repository.categorizer.categorizer_connection_repository import (
    CategorizerConnectionRepository,
)
from infrastructure.repository.entity.entity_repository import EntitySQLRepository
from infrastructure.repository.transaction.transaction_repository import (
    TransactionSQLRepository,
)

WRITE_TOOLS = {
    "categorize_spending_movements",
    "split_spending_movement",
    "exclude_spending_movement",
    "set_spending_budget",
}
MAY = {"from_date": "2026-05-01", "to_date": "2026-05-31"}


@pytest_asyncio.fixture
async def bank_txs(mcp_env):
    bank = Entity(
        id=uuid4(),
        name="Santander",
        natural_id="BSCHESMMXXX",
        type=EntityType.FINANCIAL_INSTITUTION,
        origin=EntityOrigin.EXTERNALLY_PROVIDED,
        icon_url=None,
    )
    await EntitySQLRepository(client=mcp_env.db_client).insert(bank)

    def tx(day, tx_type, amount, name):
        return AccountTx(
            id=uuid4(),
            ref=str(uuid4()),
            name=name,
            amount=Dezimal(amount),
            currency="EUR",
            type=tx_type,
            date=datetime(2026, 5, day, tzinfo=tzlocal()),
            entity=bank,
            source=DataSource.REAL,
            product_type=ProductType.ACCOUNT,
            fees=Dezimal(0),
            retentions=Dezimal(0),
        )

    txs = {
        "income": tx(4, TxType.INFLOW, "1000", "Ingreso"),
        "shop": tx(5, TxType.OUTFLOW, "80", "COMPRA MERCADONA"),
        "cash": tx(6, TxType.OUTFLOW, "100", "REINTEGRO CAJERO"),
    }
    await TransactionSQLRepository(client=mcp_env.db_client).save(
        Transactions(investment=[], account=list(txs.values()))
    )
    return txs


async def _call(client, name, args=None):
    result = await client.call_tool(name, args or {})
    text = result.content[0].text
    return text if result.is_error else json.loads(text)


@pytest.mark.asyncio
async def test_read_only_access_can_analyze_but_not_change(mcp_env, bank_txs):
    config = await mcp_env.configure(enabled=True, read_only=True)
    async with mcp_env.connect(config["token"]) as client:
        tools = {tool.name for tool in (await client.list_tools()).tools}
        assert not WRITE_TOOLS & tools
        analysis = await _call(client, "get_spending_analysis", MAY)
        movements = await _call(
            client, "list_spending_movements", {**MAY, "search": "mercadona"}
        )
        profile = await _call(client, "get_spending_profile")

    assert analysis["totals"]["income"] == 1000
    assert analysis["totals"]["expenses"] == 180
    assert analysis["uncategorized_count"] == 2
    assert [m["id"] for m in movements["movements"]] == [str(bank_txs["shop"].id)]
    assert "groceries" in {c["id"] for c in profile["expense_categories"]}


@pytest.mark.asyncio
async def test_changes_are_reflected_in_the_analysis(mcp_env, bank_txs):
    config = await mcp_env.configure(enabled=True, read_only=False)
    shop, cash = str(bank_txs["shop"].id), str(bank_txs["cash"].id)
    async with mcp_env.connect(config["token"]) as client:
        await _call(
            client,
            "categorize_spending_movements",
            {"assignments": [{"movement_id": shop, "category": "groceries"}]},
        )
        await _call(
            client,
            "split_spending_movement",
            {"movement_id": cash, "parts": [{"category": "leisure", "amount": 70}]},
        )
        await _call(
            client,
            "set_spending_budget",
            {"category": "groceries", "monthly_amount": 100},
        )
        analysis = await _call(client, "get_spending_analysis", MAY)
        assert {c["category"]: c["total"] for c in analysis["by_category"]} == {
            "otherIncome": 1000,
            "groceries": -80,
            "leisure": -70,
            "cashWithdrawal": -30,
        }
        assert analysis["budgets"][0]["remaining"] == 20

        await _call(client, "exclude_spending_movement", {"movement_id": cash})
        analysis = await _call(client, "get_spending_analysis", MAY)
        assert analysis["totals"]["expenses"] == 80


@pytest.mark.asyncio
async def test_invalid_changes_are_rejected(mcp_env, bank_txs):
    config = await mcp_env.configure(enabled=True, read_only=False)

    async with mcp_env.connect(config["token"]) as client:

        async def categorize(movement_id):
            return await _call(
                client,
                "categorize_spending_movements",
                {"assignments": [{"movement_id": movement_id, "category": "pets"}]},
            )

        assert "not found" in await categorize(str(uuid4()))
        assert "is income" in await categorize(str(bank_txs["income"].id))
        assert "exceed" in await _call(
            client,
            "split_spending_movement",
            {
                "movement_id": str(bank_txs["shop"].id),
                "parts": [{"category": "pets", "amount": 500}],
            },
        )


@pytest.mark.asyncio
async def test_the_categorizer_key_never_leaves_its_storage(mcp_env):
    class Client:
        async def verify(self, connection):
            pass

    service = CategorizerService(
        CategorizerConnectionRepository(mcp_env.db_client), Client()
    )
    assert (await service.status()).connected is False
    status = await service.connect(CategorizerProvider.OPENROUTER, "sk-secret-abcd")
    assert status.key_hint == "••••abcd"
    assert (await service.status()).connected is True

    settings = await mcp_env.ucs.get_settings.execute()
    assert "sk-secret" not in repr(settings)

    await service.disconnect()
    assert (await service.status()).connected is False
