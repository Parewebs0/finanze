from datetime import date, datetime
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from application.ports.gains_timeline_port import GainsTimelinePort
from application.use_cases.get_gains_timeline import GetGainsTimelineImpl
from domain.dezimal import Dezimal
from domain.gains_timeline import (
    AssetSnapshot,
    AssetValuation,
    GainsAssetFilter,
    GainsFlow,
    GainsTimelineQuery,
)
from domain.global_position import ProductType
from domain.transactions import TxType

BUY_DAY = date(2024, 1, 10)
OUT_DAY = date(2024, 1, 30)
MONTH_END = date(2024, 1, 31)
IN_DAY = date(2024, 2, 4)
LAST_DAY = date(2024, 2, 20)

LEG_TYPES = [
    (TxType.SWITCH_FROM, TxType.SWITCH_TO),
    (TxType.TRANSFER_OUT, TxType.TRANSFER_IN),
]


def _moment(day):
    return datetime(day.year, day.month, day.day, 12)


def _flow(day, asset_key, transaction_type, amount, quantity):
    return GainsFlow(
        holder="broker",
        product_type=ProductType.FUND,
        asset_key=asset_key,
        moment=_moment(day),
        amount=Dezimal(amount),
        currency="EUR",
        quantity=Dezimal(quantity),
        transaction_type=transaction_type,
    )


def _snapshot(day, *positions):
    return AssetSnapshot(
        holder="broker",
        moment=_moment(day),
        valuations=[
            AssetValuation(
                product_type=ProductType.FUND,
                asset_key=asset_key,
                currency="EUR",
                quantity=Dezimal(quantity),
                market_value=Dezimal(value),
                cost_basis=Dezimal(cost),
            )
            for asset_key, quantity, value, cost in positions
        ],
    )


def _transfer(out_type, in_type, in_day=IN_DAY):
    # 1000 invested, worth 1050 by the time it moves
    return [
        _flow(BUY_DAY, "SRC", TxType.BUY, "1000", "100"),
        _flow(OUT_DAY, "SRC", out_type, "1050", "100"),
        _flow(in_day, "DST", in_type, "1050", "50"),
    ]


async def _metrics(flows, snapshots=(), from_date=None, to_date=LAST_DAY):
    port = AsyncMock(spec=GainsTimelinePort)
    port.get_data_version.return_value = "1"
    port.get_asset_snapshots.return_value = list(snapshots)
    port.get_flows.return_value = flows
    port.get_settlements.return_value = []
    exchange = AsyncMock()
    exchange.get.return_value = {}
    entity = AsyncMock()
    entity.get_disabled_entities.return_value = []

    result = await GetGainsTimelineImpl(port, exchange, entity, AsyncMock()).execute(
        GainsTimelineQuery(
            assets=[GainsAssetFilter(product_type=ProductType.FUND)],
            entities=[uuid4()],
            from_date=from_date,
            to_date=to_date,
        )
    )
    return {point.date: point.metrics for point in result.points}


def _assert_metrics(metrics, value, cost_basis, net_contributions, gain):
    assert (
        metrics.value,
        metrics.cost_basis,
        metrics.net_contributions,
        metrics.gain,
    ) == (
        Dezimal(value),
        Dezimal(cost_basis),
        Dezimal(net_contributions),
        Dezimal(gain),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("out_type,in_type", LEG_TYPES)
@pytest.mark.parametrize("in_day", [IN_DAY, date(2024, 2, 9)])
async def test_slow_transfer_does_not_empty_a_replayed_portfolio(
    out_type, in_type, in_day
):
    metrics = await _metrics(_transfer(out_type, in_type, in_day))

    _assert_metrics(metrics[MONTH_END], 1050, 1000, 1000, 50)
    _assert_metrics(metrics[in_day], 1050, 1000, 1000, 50)
    assert all(point.value > 0 for point in metrics.values())


@pytest.mark.asyncio
@pytest.mark.parametrize("out_type,in_type", LEG_TYPES)
async def test_range_ending_mid_transfer_keeps_the_travelling_money(out_type, in_type):
    metrics = await _metrics(_transfer(out_type, in_type), to_date=MONTH_END)

    _assert_metrics(metrics[MONTH_END], 1050, 1000, 1000, 50)


@pytest.mark.asyncio
@pytest.mark.parametrize("out_type,in_type", LEG_TYPES)
@pytest.mark.parametrize("from_date", [date(2024, 2, 1), IN_DAY])
async def test_range_starting_mid_transfer_opens_with_the_travelling_money(
    out_type, in_type, from_date
):
    metrics = await _metrics(_transfer(out_type, in_type), from_date=from_date)

    assert min(metrics) == from_date
    for point in metrics.values():
        _assert_metrics(point, 1050, 1000, 0, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("out_type,in_type", LEG_TYPES)
async def test_transfer_legs_landing_on_different_days_keep_the_total(
    out_type, in_type
):
    metrics = await _metrics(
        [
            _flow(BUY_DAY, "SRC", TxType.BUY, "1000", "100"),
            _flow(OUT_DAY, "SRC", out_type, "630", "60"),
            _flow(OUT_DAY, "SRC", out_type, "420", "40"),
            _flow(date(2024, 2, 1), "A", in_type, "630", "6"),
            _flow(date(2024, 2, 5), "B", in_type, "420", "4"),
        ]
    )

    for day, point in metrics.items():
        if day >= OUT_DAY:
            _assert_metrics(point, 1050, 1000, 1000, 50)


@pytest.mark.asyncio
async def test_slow_transfer_from_an_unknown_source_is_a_contribution():
    flows = _transfer(TxType.SWITCH_FROM, TxType.SWITCH_TO)[1:]

    metrics = await _metrics(flows)

    # nothing says what the source cost, so its gain cannot be invented
    _assert_metrics(metrics[IN_DAY], 1050, 1050, 1050, 0)


@pytest.mark.asyncio
async def test_sale_and_later_purchase_still_empties_the_portfolio():
    metrics = await _metrics(_transfer(TxType.SELL, TxType.BUY))

    _assert_metrics(metrics[MONTH_END], 0, 0, -50, 50)


@pytest.mark.asyncio
@pytest.mark.parametrize("out_type,in_type", LEG_TYPES)
async def test_stored_cost_after_slow_transfer_does_not_lower_contributions(
    out_type, in_type
):
    # the entity reports the original cost, carried over by the transfer
    metrics = await _metrics(
        _transfer(out_type, in_type),
        [_snapshot(date(2024, 2, 8), ("DST", "50", "1060", "1000"))],
    )

    _assert_metrics(max(metrics.items())[1], 1060, 1000, 1000, 60)


@pytest.mark.asyncio
async def test_stored_cost_is_not_a_contribution_when_the_source_was_observed():
    metrics = await _metrics(
        _transfer(TxType.SWITCH_FROM, TxType.SWITCH_TO),
        [
            _snapshot(date(2024, 1, 20), ("SRC", "100", "1050", "1000")),
            _snapshot(MONTH_END),
            _snapshot(date(2024, 2, 5), ("DST", "50", "1050", "1000")),
        ],
    )

    _assert_metrics(max(metrics.items())[1], 1050, 1000, 1000, 50)


@pytest.mark.asyncio
@pytest.mark.parametrize("out_type,in_type", LEG_TYPES)
async def test_restated_cost_after_transfer_explains_the_basis_difference(
    out_type, in_type
):
    # the entity takes the transferred amount as the cost of the new fund
    metrics = await _metrics(
        _transfer(out_type, in_type),
        [_snapshot(date(2024, 2, 8), ("DST", "50", "1060", "1050"))],
    )

    _assert_metrics(max(metrics.items())[1], 1060, 1050, 1000, 60)
