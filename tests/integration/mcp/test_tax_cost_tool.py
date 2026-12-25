import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from dateutil.tz import tzlocal

from application.use_cases.get_tax_cost import GetTaxCostImpl
from domain.dezimal import Dezimal
from domain.entity import Entity, EntityOrigin, EntityType
from domain.fetch_record import DataSource
from domain.global_position import (
    FundDetail,
    FundInvestments,
    FundType,
    GlobalPosition,
    ProductType,
)
from domain.transactions import FundTx, Transactions, TxType
from infrastructure.repository.entity.entity_repository import EntitySQLRepository
from infrastructure.repository.transaction.transaction_repository import (
    TransactionSQLRepository,
)

OLD, NEW, UNKNOWN = "IE00DEMO0001", "IE00DEMO0002", "IE00DEMO0003"
LEAVING = "IE00DEMO0004"


@pytest.mark.asyncio
async def test_tax_cost_follows_a_switch_stored_as_two_transactions(mcp_env):
    broker = Entity(
        id=uuid4(),
        name="Broker Uno",
        natural_id="DEMOESMM",
        type=EntityType.FINANCIAL_INSTITUTION,
        origin=EntityOrigin.EXTERNALLY_PROVIDED,
        icon_url=None,
    )
    await EntitySQLRepository(client=mcp_env.db_client).insert(broker)

    def tx(type_, isin, moment, units, amount):
        return FundTx(
            id=uuid4(),
            ref=str(uuid4()),
            name=isin,
            amount=Dezimal(amount),
            net_amount=Dezimal(amount),
            currency="EUR",
            type=type_,
            date=moment.replace(tzinfo=tzlocal()),
            entity=broker,
            source=DataSource.REAL,
            product_type=ProductType.FUND,
            fund_type=FundType.MUTUAL_FUND,
            shares=Dezimal(units),
            price=Dezimal(1),
            fees=Dezimal(0),
            isin=isin,
        )

    def fund(isin, units, value, initial_investment):
        return FundDetail(
            id=uuid4(),
            name=isin,
            isin=isin,
            market=None,
            shares=Dezimal(units),
            market_value=Dezimal(value),
            currency="EUR",
            type=FundType.MUTUAL_FUND,
            initial_investment=Dezimal(initial_investment),
        )

    two_days_ago = datetime.now() - timedelta(days=2)
    transactions = TransactionSQLRepository(client=mcp_env.db_client)
    await transactions.save(
        Transactions(
            investment=[
                tx(TxType.BUY, OLD, datetime(2024, 1, 10), 100, 1000),
                tx(TxType.TRANSFER_OUT, OLD, datetime(2025, 1, 10), 100, 1500),
                tx(TxType.TRANSFER_IN, NEW, datetime(2025, 1, 22), 50, 1500),
                tx(TxType.BUY, LEAVING, datetime(2024, 3, 10), 10, 200),
                tx(TxType.TRANSFER_OUT, LEAVING, two_days_ago, 10, 250),
            ],
            account=[],
        )
    )
    mcp_env.position_port.get_last_by_entity_broken_down.return_value = {
        broker: [
            GlobalPosition(
                id=uuid4(),
                entity=broker,
                products={
                    ProductType.FUND: FundInvestments(
                        [fund(NEW, 50, 1600, 1500), fund(UNKNOWN, 5, 90, 80)]
                    )
                },
            )
        ]
    }
    entities = SimpleNamespace(get_disabled_entities=_no_entities)
    mcp_env.ucs.get_tax_cost.execute = GetTaxCostImpl(
        mcp_env.position_port, transactions, entities
    ).execute

    # Read-only access is enough
    token = (await mcp_env.configure(enabled=True, read_only=True))["token"]
    async with mcp_env.connect(token) as client:
        [tool] = [
            t for t in (await client.list_tools()).tools if t.name == "get_tax_cost"
        ]
        result = await client.call_tool("get_tax_cost", {})

    assert "ESTIMATE" in tool.description
    assert "does not replace the tax data" in tool.description
    assert "average_buy_price from get_positions are NOT" in tool.description
    assert not result.is_error, result.content[0].text
    report = json.loads(result.content[0].text)
    assert report["estimate"] is True
    switched, unknown = report["positions"]
    assert switched["history_complete"] is True
    assert switched["tax_cost"] == 1000
    assert switched["unrealized_tax_gain"] == 600
    assert switched["lots"] == [
        {"units": 50, "currency": "EUR", "acquired": "2024-01-10", "cost": 1000}
    ]
    assert unknown["history_complete"] is False
    assert unknown["issues"] == ["UNITS_NOT_IN_HISTORY"]
    assert "tax_cost" not in unknown
    [travelling] = report["unsettled_switches"]
    assert travelling["status"] == "IN_TRANSIT"
    assert travelling["isin"] == LEAVING
    assert travelling["tax_cost"] == 200
    assert travelling["lots"][0]["acquired"] == "2024-03-10"
    assert mcp_env.catalog.get("get_tax_cost").category.value == "positions"


async def _no_entities():
    return []
