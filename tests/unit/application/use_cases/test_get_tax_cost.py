from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from application.use_cases.get_tax_cost import GetTaxCostImpl
from domain.dezimal import Dezimal
from domain.global_position import EquityType, FundType, ProductType
from domain.transactions import Transactions
from domain.use_cases.get_tax_cost import TaxCostQuery


def _entry(isin, units, type_):
    return SimpleNamespace(
        isin=isin,
        name=isin,
        shares=Dezimal(units),
        market_value=Dezimal(100),
        currency="EUR",
        type=type_,
    )


def _position(product, *entries):
    return SimpleNamespace(products={product: SimpleNamespace(entries=list(entries))})


@pytest.mark.asyncio
async def test_holdings_are_added_up_before_filtering_by_entity():
    first, second = SimpleNamespace(id=uuid4()), SimpleNamespace(id=uuid4())
    disabled = SimpleNamespace(id=uuid4())
    position_port, transaction_port, entity_port = (AsyncMock() for _ in range(3))
    entity_port.get_disabled_entities.return_value = [disabled]
    transaction_port.get_all.return_value = Transactions(investment=[], account=[])

    class _Key(SimpleNamespace):
        __hash__ = object.__hash__

    position_port.get_last_by_entity_broken_down.return_value = {
        _Key(id=first.id): [
            _position(
                ProductType.FUND,
                _entry("FUND-A", 10, FundType.MUTUAL_FUND),
                _entry("PLAN-A", 10, FundType.PENSION_FUND),
            )
        ],
        _Key(id=second.id): [
            _position(ProductType.FUND, _entry("FUND-A", 5, FundType.MUTUAL_FUND)),
            _position(ProductType.STOCK_ETF, _entry("STOCK-A", 1, EquityType.ETF)),
        ],
    }
    use_case = GetTaxCostImpl(position_port, transaction_port, entity_port)

    everything = await use_case.execute(TaxCostQuery())
    chosen = await use_case.execute(TaxCostQuery(entities=[first.id]))

    assert [(p.isin, p.units) for p in everything.positions] == [
        ("FUND-A", Dezimal(15)),
        ("STOCK-A", Dezimal(1)),
    ]
    assert [(p.isin, p.units) for p in chosen.positions] == [("FUND-A", Dezimal(15))]
    assert transaction_port.get_all.await_args.kwargs["excluded_entities"] == [
        disabled.id
    ]
    query = position_port.get_last_by_entity_broken_down.await_args.args[0]
    assert query.excluded_entities == [disabled.id]
