import json
from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from dateutil.tz import tzlocal

from application.use_cases.categorizer import CategorizerService
from domain.categorizer import CategorizerProvider
from domain.dezimal import Dezimal
from domain.available_sources import FinancialEntityStatus
from domain.entity import Entity, EntityOrigin, EntityType, Feature
from domain.exception.exceptions import TooManyRequests
from domain.fetch_record import DataSource
from domain.fetch_result import FetchResult, FetchResultCode
from domain.global_position import ProductType
from domain.mcp import McpToolCategory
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
    "match_spending_reimbursement",
    "split_spending_movement",
    "exclude_spending_movement",
    "mark_business_movement",
    "set_spending_budget",
    "set_spending_preferences",
    "refresh_bank_data",
}
MAY = {"from_date": "2026-05-01", "to_date": "2026-05-31"}


@pytest_asyncio.fixture
async def bank_txs(mcp_env):
    bank = Entity(
        id=uuid4(),
        name="Banco Uno",
        natural_id="DEMOESMM",
        type=EntityType.FINANCIAL_INSTITUTION,
        origin=EntityOrigin.EXTERNALLY_PROVIDED,
        icon_url=None,
    )
    await EntitySQLRepository(client=mcp_env.db_client).insert(bank)

    def tx(day, amount, name):
        return AccountTx(
            id=uuid4(),
            ref=str(uuid4()),
            name=name,
            amount=Dezimal(str(abs(amount))),
            currency="EUR",
            type=TxType.INFLOW if amount > 0 else TxType.OUTFLOW,
            date=datetime(2026, 5, day, tzinfo=tzlocal()),
            entity=bank,
            source=DataSource.REAL,
            product_type=ProductType.ACCOUNT,
            fees=Dezimal(0),
            retentions=Dezimal(0),
        )

    txs = {
        "pay": tx(4, 1000, "TRANSFERENCIA DE DEMO SL, CONCEPTO Nómina"),
        "shop": tx(5, -80, "COMPRA EN MERCADONA, SORIA, TARJETA 4111111111111111"),
        "odd": tx(6, -30, "PAGO MOVIL EN XYZW, SORIA ES"),
        "odd2": tx(7, -20, "PAGO MOVIL EN XYZW, SORIA ES"),
        "dinner": tx(8, -40, "PAGO MOVIL EN BAR LOLA, SORIA ES"),
        "half": tx(9, 20, "BIZUM DE ANA RUIZ CONCEPTO Sin concepto"),
        "vault": tx(10, -500, "To Cuenta Remunerada"),
    }
    await TransactionSQLRepository(client=mcp_env.db_client).save(
        Transactions(investment=[], account=list(txs.values()))
    )
    return {key: str(value.id) for key, value in txs.items()}


async def _call(client, name, args=None):
    result = await client.call_tool(name, args or {})
    text = result.content[0].text
    return text if result.is_error else json.loads(text)


@pytest.mark.asyncio
async def test_read_only_access_sees_everything_and_changes_nothing(mcp_env, bank_txs):
    config = await mcp_env.configure(enabled=True, read_only=True)
    async with mcp_env.connect(config["token"]) as client:
        tools = {tool.name for tool in (await client.list_tools()).tools}
        assert not WRITE_TOOLS & tools
        analysis = await _call(client, "get_spending_analysis", MAY)
        movements = await _call(
            client, "list_spending_movements", {**MAY, "search": "mercadona"}
        )
        review = await _call(client, "get_spending_review", MAY)
        trends = await _call(
            client, "get_spending_trends", {"months": 2, "to_date": "2026-05-31"}
        )
        overview = await _call(client, "get_financial_overview")
        insights = await _call(client, "get_spending_insights")
        business = await _call(client, "get_business_summary", MAY)
        profile = await _call(client, "get_spending_profile")

    assert analysis["totals"]["income"] == 1020
    assert analysis["totals"]["consumption"] == 170
    assert analysis["data_quality"]["uncategorized_count"] == 2
    assert [m["id"] for m in movements["movements"]] == [bank_txs["shop"]]
    assert "4111111111111111" not in json.dumps(movements)
    assert review["uncategorized_merchants"][0]["count"] == 2
    assert review["suggested_reimbursements"][0]["expense"]["id"] == bank_txs["dinner"]
    assert trends[-1]["consumption"] == 170
    assert overview["savings_pockets"][0]["balance"] == 500
    assert overview["net_worth"] == 500
    assert "alerts" in insights or insights["currency"] == "EUR"
    assert business["invoiced_received"] == 0
    assert "groceries" in {c["id"] for c in profile["categories"]}


@pytest.mark.asyncio
async def test_changes_are_reflected_in_the_analysis(mcp_env, bank_txs):
    config = await mcp_env.configure(enabled=True, read_only=False)
    async with mcp_env.connect(config["token"]) as client:
        # One assignment covers the merchant
        await _call(
            client,
            "categorize_spending_movements",
            {"assignments": [{"movement_id": bank_txs["odd"], "category": "leisure"}]},
        )
        await _call(
            client,
            "match_spending_reimbursement",
            {"received_id": bank_txs["half"], "expense_id": bank_txs["dinner"]},
        )
        await _call(
            client,
            "split_spending_movement",
            {
                "movement_id": bank_txs["shop"],
                "parts": [{"category": "pets", "amount": 30}],
            },
        )
        await _call(
            client,
            "set_spending_budget",
            {"category": "groceries", "monthly_amount": 100},
        )
        await _call(client, "mark_business_movement", {"movement_id": bank_txs["odd2"]})
        await _call(
            client,
            "set_spending_preferences",
            {
                "savings_pocket": "Cuenta Remunerada",
                "savings_pocket_balance": 900,
                "emergency_fund_months": 6,
            },
        )
        analysis = await _call(client, "get_spending_analysis", MAY)
        assert analysis["totals"]["income"] == 1000
        assert {c["category"]: c["total"] for c in analysis["by_category"]} == {
            "groceries": 50,
            "leisure": 50,
            "pets": 30,
            "restaurants": 20,
        }
        assert analysis["budgets"][0]["remaining"] == 50
        business = await _call(client, "get_business_summary", MAY)
        assert business["expenses"] == 20
        overview = await _call(client, "get_financial_overview")
        assert overview["savings_pockets"][0]["balance"] == 900

        await _call(
            client, "exclude_spending_movement", {"movement_id": bank_txs["dinner"]}
        )
        analysis = await _call(client, "get_spending_analysis", MAY)
        assert analysis["totals"]["consumption"] == 130


@pytest.mark.asyncio
async def test_changes_can_be_limited_to_spending(mcp_env, bank_txs):
    everything = [c.value for c in McpToolCategory]
    config = await mcp_env.configure(
        enabled=True,
        read_only=False,
        category_access={
            c: {"read_enabled": True, "write_enabled": c == "activity_labels"}
            for c in everything
        },
    )
    async with mcp_env.connect(config["token"]) as client:
        tools = (await client.list_tools()).tools
    writes = {t.name for t in tools if not t.annotations.read_only_hint}
    assert WRITE_TOOLS <= writes
    assert not any("position" in name or "real_estate" in name for name in writes)


@pytest.mark.asyncio
async def test_invalid_changes_are_rejected(mcp_env, bank_txs):
    config = await mcp_env.configure(enabled=True, read_only=False)

    async with mcp_env.connect(config["token"]) as client:

        async def categorize(movement_id, category="pets"):
            return await _call(
                client,
                "categorize_spending_movements",
                {"assignments": [{"movement_id": movement_id, "category": category}]},
            )

        assert "not found" in await categorize(str(uuid4()))
        assert "income" in await categorize(bank_txs["pay"])
        assert "expense" in await categorize(bank_txs["shop"], "salary")
        assert "exceed" in await _call(
            client,
            "split_spending_movement",
            {
                "movement_id": bank_txs["shop"],
                "parts": [{"category": "pets", "amount": 500}],
            },
        )
        assert "received" in await _call(
            client, "match_spending_reimbursement", {"received_id": bank_txs["shop"]}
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


@pytest.mark.asyncio
async def test_refresh_covers_every_bank_and_survives_a_failure(mcp_env):
    def source(name, external=None, accounts=None, status="CONNECTED"):
        return SimpleNamespace(
            id=uuid4(),
            name=name,
            type=EntityType.FINANCIAL_INSTITUTION,
            origin=EntityOrigin.EXTERNALLY_PROVIDED
            if external
            else EntityOrigin.NATIVE,
            status=FinancialEntityStatus(status),
            external_entity_id=external,
            accounts=accounts,
            features=[Feature.POSITION, Feature.TRANSACTIONS],
        )

    limited, healthy = uuid4(), uuid4()
    mcp_env.ucs.get_available_entities.execute.return_value = SimpleNamespace(
        entities=[
            source("Limited", external=limited),
            source("Healthy", external=healthy),
            source("Broker", accounts=[SimpleNamespace(id=uuid4())]),
            source("Unused", status="DISCONNECTED"),
        ]
    )

    async def fetch_external(request):
        if request.external_entity_id == limited:
            raise TooManyRequests()
        return FetchResult(FetchResultCode.COMPLETED)

    mcp_env.ucs.fetch_external_financial_data.execute.side_effect = fetch_external
    mcp_env.ucs.fetch_financial_data.execute.return_value = FetchResult(
        FetchResultCode.LOGIN_REQUIRED
    )
    config = await mcp_env.configure(enabled=True, read_only=False)
    async with mcp_env.connect(config["token"]) as client:
        response = await _call(client, "refresh_bank_data")

    assert {r["entity"]: r["code"] for r in response["results"]} == {
        "Limited": "COOLDOWN",
        "Healthy": "COMPLETED",
        "Broker": "LOGIN_REQUIRED",
    }
    request = mcp_env.ucs.fetch_financial_data.execute.call_args.args[0]
    assert request.login_options.avoid_new_login is True
