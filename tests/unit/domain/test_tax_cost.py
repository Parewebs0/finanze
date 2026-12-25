from datetime import date, datetime
from uuid import uuid4

import pytest

from domain.dezimal import Dezimal
from domain.entity import Entity, EntityOrigin, EntityType
from domain.fetch_record import DataSource
from domain.global_position import FundType, ProductType
from domain.tax_cost.lots import (
    Holding,
    TaxCostIssue,
    TaxSwitchStatus,
    build_tax_cost,
)
from domain.tax_cost.switches import pair_switches
from domain.transactions import FundTx, StockTx, TxType


def _entity(name):
    return Entity(
        id=uuid4(),
        name=name,
        natural_id=None,
        type=EntityType.FINANCIAL_INSTITUTION,
        origin=EntityOrigin.MANUAL,
        icon_url=None,
    )


BROKER = _entity("Broker Uno")
OTHER = _entity("Broker Dos")
A, B, C, D = "FUND-A", "FUND-B", "FUND-C", "FUND-D"


def _d(value):
    return Dezimal(str(value))


def _tx(cls, type_, isin, day, units, amount, fees=0, entity=BROKER, **extra):
    return cls(
        id=uuid4(),
        ref=str(uuid4()),
        name=isin,
        amount=_d(amount),
        currency=extra.pop("currency", "EUR"),
        type=type_,
        date=datetime.fromisoformat(day),
        entity=entity,
        source=DataSource.REAL,
        product_type=(ProductType.FUND if cls is FundTx else ProductType.STOCK_ETF),
        shares=None if units is None else _d(units),
        price=_d(1),
        fees=_d(fees),
        isin=isin,
        **extra,
    )


def fund(type_, isin, day, units, amount, **kwargs):
    return _tx(FundTx, type_, isin, day, units, amount, **kwargs)


def stock(type_, isin, day, units, amount, **kwargs):
    return _tx(StockTx, type_, isin, day, units, amount, **kwargs)


def switch(source, day_out, units_out, target, day_in, units_in, amount, **kwargs):
    return [
        fund(TxType.TRANSFER_OUT, source, day_out, units_out, amount, **kwargs),
        fund(TxType.TRANSFER_IN, target, day_in, units_in, amount, **kwargs),
    ]


def held(isin, units, value, entity=BROKER, currency="EUR", product=ProductType.FUND):
    return Holding(isin, isin, product, _d(units), _d(value), currency, entity.id)


TODAY = date(2025, 1, 1)


def build_tax_positions(txs, holdings):
    return build_tax_cost(txs, holdings, TODAY).positions


def unsettled(txs, *holdings, today):
    report = build_tax_cost(txs, list(holdings), date.fromisoformat(today))
    return report.unsettled_switches


def one(txs, *holdings):
    [position] = build_tax_positions(txs, list(holdings))
    return position


def lots(position):
    return [
        (
            lot.acquired and lot.acquired.isoformat(),
            float(lot.units),
            None if lot.cost is None else float(lot.cost),
        )
        for lot in position.lots
    ]


def assert_no_cost(position, *issues):
    assert position.history_complete is False
    assert position.tax_cost is None
    assert position.unrealized_tax_gain is None
    assert set(position.issues) == set(issues)


TWO_BUYS = [
    fund(TxType.BUY, A, "2020-01-10", 100, 1000),
    fund(TxType.BUY, A, "2021-01-10", 100, 2000),
]


class TestPurchasesAndSales:
    def test_purchase(self):
        position = one([TWO_BUYS[0]], held(A, 100, 1500))

        assert position.history_complete is True
        assert position.tax_cost == _d(1000)
        assert position.unrealized_tax_gain == _d(500)
        assert position.units_without_cost is None
        assert position.issues == []
        assert lots(position) == [("2020-01-10", 100, 1000)]

    def test_partial_sale_uses_the_oldest_lots(self):
        txs = [*TWO_BUYS, fund(TxType.SELL, A, "2022-01-10", 150, 3300)]

        position = one(txs, held(A, 50, 1200))

        assert lots(position) == [("2021-01-10", 50, 1000)]
        assert position.tax_cost == _d(1000)
        [sale] = position.sales
        assert (sale.tax_cost, sale.tax_gain) == (_d(2000), _d(1300))

    def test_stock_fees_add_to_the_cost_and_reduce_the_proceeds(self):
        txs = [
            stock(TxType.BUY, "STOCK-A", "2020-01-10", 10, 100, fees=2),
            stock(TxType.SELL, "STOCK-A", "2021-01-10", 5, 80, fees=3),
        ]

        position = one(txs, held("STOCK-A", 5, 90, product=ProductType.STOCK_ETF))

        assert position.tax_cost == _d(51)
        assert position.unrealized_tax_gain == _d(39)
        [sale] = position.sales
        assert sale.net_proceeds == _d(77)
        assert sale.tax_gain == _d(26)

    def test_lots_are_shared_by_every_broker(self):
        txs = [
            stock(TxType.BUY, "STOCK-A", "2020-01-10", 10, 100, entity=OTHER),
            stock(TxType.BUY, "STOCK-A", "2021-01-10", 10, 200),
            stock(TxType.SELL, "STOCK-A", "2022-01-10", 10, 300),
        ]

        # Sold in one broker, but the oldest lot was in the other
        position = one(txs, held("STOCK-A", 10, 300, entity=OTHER))

        assert lots(position) == [("2021-01-10", 10, 200)]
        assert position.sales[0].tax_cost == _d(100)

    def test_moving_to_another_broker_keeps_the_lots(self):
        txs = [
            stock(TxType.BUY, "STOCK-A", "2020-01-10", 10, 100),
            stock(TxType.TRANSFER_OUT, "STOCK-A", "2021-01-10", 10, 0),
            stock(TxType.TRANSFER_IN, "STOCK-A", "2021-01-13", 10, 0, entity=OTHER),
        ]

        position = one(txs, held("STOCK-A", 10, 300, entity=OTHER))

        assert position.tax_cost == _d(100)
        assert lots(position) == [("2020-01-10", 10, 100)]

    def test_split_recorded_by_two_brokers_applies_once(self):
        def split(entity):
            return stock(
                TxType.SPLIT, "STOCK-A", "2021-01-10", None, 0,
                entity=entity, split_ratio=_d(4),
            )  # fmt: skip

        txs = [
            stock(TxType.BUY, "STOCK-A", "2020-01-10", 10, 100),
            stock(TxType.BUY, "STOCK-A", "2020-02-10", 10, 100, entity=OTHER),
            split(BROKER),
            split(OTHER),
        ]

        position = one(txs, held("STOCK-A", 40, 1), held("STOCK-A", 40, 1, OTHER))

        assert position.tax_cost == _d(200)
        assert position.units == _d(80)
        assert position.entity_ids == [BROKER.id, OTHER.id]

    def test_broker_rounding_is_not_a_gap(self):
        txs = [fund(TxType.BUY, A, "2020-01-10", "33.3333", 1000)]

        assert one(txs, held(A, "33.333333", 1100)).tax_cost == _d(1000)


class TestSwitches:
    def test_full_switch_keeps_dates_and_cost(self):
        txs = TWO_BUYS + switch(A, "2022-01-10", 200, B, "2022-01-13", 50, 5000)

        position = one(txs, held(B, 50, 6000))

        assert lots(position) == [("2020-01-10", 25, 1000), ("2021-01-10", 25, 2000)]
        # The amount switched, 5000, is neither the cost nor a realized gain
        assert position.tax_cost == _d(3000)
        assert position.unrealized_tax_gain == _d(3000)
        assert position.sales == []

    def test_partial_switch_moves_the_oldest_lots(self):
        txs = TWO_BUYS + switch(A, "2022-01-10", 150, B, "2022-01-13", 300, 3750)

        source, target = build_tax_positions(
            txs, [held(A, 50, 1300), held(B, 300, 4000)]
        )

        assert lots(source) == [("2021-01-10", 50, 1000)]
        assert lots(target) == [("2020-01-10", 200, 1000), ("2021-01-10", 100, 1000)]
        assert source.tax_cost + target.tax_cost == _d(3000)

    def test_chained_switches(self):
        txs = [
            TWO_BUYS[0],
            *switch(A, "2021-02-01", 100, B, "2021-02-03", 50, 1500),
            *switch(B, "2022-02-01", 25, C, "2022-02-03", 10, 900),
        ]

        middle, last = build_tax_positions(txs, [held(B, 25, 1000), held(C, 10, 950)])

        assert lots(middle) == [("2020-01-10", 25, 500)]
        assert lots(last) == [("2020-01-10", 10, 500)]

    def test_chained_switches_on_the_same_day_and_amount(self):
        first = switch(A, "2021-02-01", 100, B, "2021-02-01", 50, 1500)
        second = switch(B, "2021-02-01", 50, C, "2021-02-01", 10, 1500)

        position = one([*second, *first, TWO_BUYS[0]], held(C, 10, 1500))

        assert lots(position) == [("2020-01-10", 10, 1000)]

    def test_the_same_units_passing_through_a_fund_are_not_a_custody_move(self):
        txs = [
            TWO_BUYS[0],
            *switch(A, "2021-02-01", 100, B, "2021-02-03", 50, 1500),
            *switch(B, "2021-02-03", 50, C, "2021-02-10", 10, 1510),
        ]

        assert lots(one(txs, held(C, 10, 1500))) == [("2020-01-10", 10, 1000)]

    def test_lots_received_are_sold_by_their_original_date(self):
        txs = [
            TWO_BUYS[0],
            fund(TxType.BUY, B, "2020-06-01", 10, 700),
            *switch(A, "2021-02-01", 100, B, "2021-02-03", 10, 1500),
            fund(TxType.SELL, B, "2022-01-10", 10, 1800),
        ]

        position = one(txs, held(B, 10, 1800))

        assert position.sales[0].tax_cost == _d(1000)
        assert lots(position) == [("2020-06-01", 10, 700)]

    def test_a_similar_amount_is_used_but_reported(self):
        txs = [
            TWO_BUYS[0],
            fund(TxType.SWITCH_FROM, A, "2021-02-01", 100, "1500"),
            fund(TxType.SWITCH_TO, B, "2021-02-01", 50, "1494"),
        ]

        position = one(txs, held(B, 50, 1500))

        assert position.tax_cost == _d(1000)
        assert position.issues == [TaxCostIssue.APPROXIMATE_SWITCH]

    def test_a_switch_between_brokers_is_followed(self):
        txs = [
            TWO_BUYS[0],
            fund(TxType.TRANSFER_OUT, A, "2021-02-01", 100, 1500),
            fund(TxType.TRANSFER_IN, B, "2021-02-05", 50, 1500, entity=OTHER),
        ]

        assert one(txs, held(B, 50, 1600, entity=OTHER)).tax_cost == _d(1000)

    def test_several_switches_on_one_day_are_told_apart_by_amount(self):
        txs = [
            *TWO_BUYS,
            *switch(A, "2022-01-10", 100, B, "2022-01-13", 10, 2500),
            *switch(A, "2022-01-11", 100, C, "2022-01-13", 10, 2700),
        ]

        first, second = build_tax_positions(txs, [held(B, 10, 1), held(C, 10, 1)])

        assert first.tax_cost == _d(1000)
        assert second.tax_cost == _d(2000)

    def test_repeated_switches_between_the_same_funds(self):
        txs = [
            *TWO_BUYS,
            *switch(A, "2022-01-10", 100, B, "2022-01-13", 10, 2500),
            *switch(A, "2022-01-11", 100, B, "2022-01-14", 10, 2500),
        ]

        position = one(txs, held(B, 20, 5100))

        assert lots(position) == [("2020-01-10", 10, 1000), ("2021-01-10", 10, 2000)]


class TestSameDay:
    def _split_switch(self, first="2022-01-10", second="2022-01-10", **kwargs):
        """Fund A goes into B and C on the same day."""
        return [
            *TWO_BUYS,
            fund(TxType.TRANSFER_OUT, A, second, 100, 2700, **kwargs),
            fund(TxType.TRANSFER_OUT, A, first, 100, 2500, **kwargs),
            fund(TxType.TRANSFER_IN, B, "2022-01-13", 10, 2500),
            fund(TxType.TRANSFER_IN, C, "2022-01-13", 10, 2700),
        ]

    def test_a_fund_split_in_two_without_times_is_not_guessed(self):
        positions = build_tax_positions(
            self._split_switch(), [held(B, 10, 1), held(C, 10, 1)]
        )

        for position in positions:
            assert_no_cost(position, TaxCostIssue.SAME_DAY_ORDER)

    def test_the_time_tells_which_left_first(self):
        txs = self._split_switch("2022-01-10T09:00", "2022-01-10T12:00")

        first, second = build_tax_positions(txs, [held(B, 10, 1), held(C, 10, 1)])

        assert (first.tax_cost, second.tax_cost) == (_d(1000), _d(2000))

    def test_the_order_does_not_matter_with_a_single_lot(self):
        txs = self._split_switch()[2:] + [fund(TxType.BUY, A, "2020-01-10", 200, 3000)]

        first, second = build_tax_positions(txs, [held(B, 10, 1), held(C, 10, 1)])

        assert (first.tax_cost, second.tax_cost) == (_d(1500), _d(1500))

    def test_older_lots_arriving_the_day_some_units_leave(self):
        txs = [
            TWO_BUYS[0],
            fund(TxType.BUY, B, "2021-01-10", 10, 700),
            *switch(A, "2022-01-10", 100, B, "2022-01-13", 10, 1500),
            fund(TxType.SELL, B, "2022-01-13", 10, 1500),
        ]

        position = one(txs, held(B, 10, 1500))

        assert_no_cost(position, TaxCostIssue.SAME_DAY_ORDER)
        assert position.sales[0].tax_cost is None

    def test_lots_bought_on_the_same_day_leave_in_proportion(self):
        txs = [
            fund(TxType.BUY, A, "2020-01-10", 100, 1000),
            fund(TxType.BUY, B, "2020-01-10", 100, 3000),
            *switch(A, "2022-01-10", 100, C, "2022-01-13", 100, 2500),
            *switch(B, "2022-01-10", 100, C, "2022-01-13", 100, 2700),
            fund(TxType.SELL, C, "2023-01-10", 50, 1500),
        ]

        position = one(txs, held(C, 150, 4000))

        assert position.tax_cost == _d(3000)
        assert position.sales[0].tax_cost == _d(1000)
        assert position.issues == [TaxCostIssue.SAME_DAY_PURCHASES]


class TestNothingIsInvented:
    def test_purchase_before_the_known_history(self):
        position = one([TWO_BUYS[1]], held(A, 150, 4000))

        assert_no_cost(position, TaxCostIssue.UNITS_NOT_IN_HISTORY)
        assert position.units_without_cost == _d(50)
        assert lots(position) == [("2021-01-10", 100, 2000)]

    def test_position_without_transactions(self):
        position = one([], held(A, 150, 4000))

        assert_no_cost(position, TaxCostIssue.UNITS_NOT_IN_HISTORY)
        assert position.units_without_cost == _d(150)

    def test_sale_missing_from_the_history(self):
        assert_no_cost(
            one(TWO_BUYS, held(A, 50, 1000)), TaxCostIssue.UNITS_ABOVE_POSITION
        )

    def test_switch_in_without_its_origin(self):
        txs = [fund(TxType.TRANSFER_IN, B, "2022-01-13", 50, 5000)]

        position = one(txs, held(B, 50, 6000))

        assert_no_cost(position, TaxCostIssue.SWITCH_WITHOUT_ORIGIN)
        assert lots(position) == [(None, 50, None)]

    def test_unknown_units_travel_with_a_switch(self):
        txs = [
            TWO_BUYS[0],
            *switch(A, "2022-01-10", 200, B, "2022-01-13", 50, 5000),
        ]

        position = one(txs, held(B, 50, 6000))

        assert_no_cost(position, TaxCostIssue.PURCHASE_NOT_IN_HISTORY)
        assert position.units_without_cost == _d(25)
        assert lots(position) == [("2020-01-10", 25, 1000), (None, 25, None)]

    def test_a_missing_purchase_also_reaches_the_destination(self):
        # 50 more units are held in A: if they are older, they went to B first
        txs = TWO_BUYS + switch(A, "2022-01-10", 100, B, "2022-01-13", 10, 2500)

        source, target = build_tax_positions(txs, [held(A, 150, 1), held(B, 10, 1)])

        assert_no_cost(source, TaxCostIssue.UNITS_NOT_IN_HISTORY)
        assert_no_cost(target, TaxCostIssue.INCOMPLETE_ORIGIN)

    def test_a_purchase_found_missing_later_also_reaches_the_destination(self):
        txs = [
            TWO_BUYS[0],
            *switch(A, "2021-02-01", 60, B, "2021-02-03", 6, 900),
            fund(TxType.SELL, A, "2022-01-10", 90, 1500),
        ]

        assert_no_cost(one(txs, held(B, 6, 1000)), TaxCostIssue.INCOMPLETE_ORIGIN)

    def test_a_missing_sale_also_reaches_the_destination(self):
        txs = TWO_BUYS + switch(A, "2022-01-10", 100, B, "2022-01-13", 10, 2500)

        # A should still have 100 units: if they were sold before the switch,
        # B received the second purchase and not the first
        assert_no_cost(one(txs, held(B, 10, 1)), TaxCostIssue.INCOMPLETE_ORIGIN)

    @pytest.mark.parametrize("target", [C, D])
    def test_equal_switches_that_fit_each_other_are_not_guessed(self, target):
        txs = [
            fund(TxType.BUY, A, "2020-01-10", 100, 1000),
            fund(TxType.BUY, B, "2021-01-10", 100, 2000),
            *switch(A, "2022-01-10", 100, C, "2022-01-13", 10, 2500),
            *switch(B, "2022-01-10", 100, D, "2022-01-13", 10, 2500),
        ]

        assert_no_cost(one(txs, held(target, 10, 1)), TaxCostIssue.AMBIGUOUS_SWITCH)

    def test_sale_that_mixes_known_and_unknown_purchases(self):
        txs = [
            TWO_BUYS[0],
            fund(TxType.TRANSFER_IN, A, "2021-01-13", 100, 1500),
            fund(TxType.SELL, A, "2022-01-10", 100, 2000),
        ]

        position = one(txs, held(A, 100, 2000))

        # The units received may be older or newer than the known lot
        assert_no_cost(
            position, TaxCostIssue.SWITCH_WITHOUT_ORIGIN, TaxCostIssue.UNKNOWN_ORDER
        )
        assert position.sales[0].tax_cost is None

    def test_an_old_gap_does_not_matter_once_everything_was_sold(self):
        txs = [
            fund(TxType.SELL, A, "2019-01-10", 100, 900),
            *TWO_BUYS,
        ]

        position = one(txs, held(A, 200, 5000))

        assert position.tax_cost == _d(3000)
        assert position.sales[0].tax_cost is None

    def test_corporate_actions_and_free_units_have_no_cost(self):
        exchanged = one(
            [stock(TxType.SWAP_TO, "STOCK-A", "2021-01-10", 10, 100)],
            held("STOCK-A", 10, 100),
        )
        free = one(
            [stock(TxType.BUY, "STOCK-A", "2021-01-10", 10, 0)],
            held("STOCK-A", 10, 100),
        )

        assert_no_cost(exchanged, TaxCostIssue.UNSUPPORTED_OPERATION)
        assert_no_cost(free, TaxCostIssue.PURCHASE_WITHOUT_AMOUNT)

    def test_currencies_are_never_added_together(self):
        txs = [
            fund(TxType.BUY, A, "2020-01-10", 100, 1000, currency="USD"),
            fund(TxType.BUY, A, "2020-01-10", 100, 1000),
        ]

        position = one(txs, held(A, 200, 5000))

        assert_no_cost(position, TaxCostIssue.CURRENCY_MISMATCH)
        assert [(lot.currency, lot.cost) for lot in position.lots] == [
            ("EUR", _d(1000)),
            ("USD", _d(1000)),
        ]

    def test_other_currencies_are_flagged(self):
        txs = [fund(TxType.BUY, A, "2020-01-10", 100, 1000, currency="USD")]

        position = one(txs, held(A, 100, 1200, currency="USD"))

        assert position.tax_cost == _d(1000)
        assert position.issues == [TaxCostIssue.NOT_IN_EUROS]

    def test_holdings_without_isin_stay_apart(self):
        positions = build_tax_positions([], [held("", 1, 10), held("", 2, 20)])

        assert [p.units for p in positions] == [_d(1), _d(2)]
        assert all(TaxCostIssue.NO_ISIN in p.issues for p in positions)


class TestUnsettledSwitches:
    LEAVING = fund(TxType.TRANSFER_OUT, A, "2022-01-10", 150, 3750)

    def test_in_transit_keeps_cost_and_dates_apart_from_the_positions(self):
        report = build_tax_cost(
            [*TWO_BUYS, self.LEAVING], [held(A, 50, 1300)], date(2022, 1, 24)
        )

        [position] = report.positions
        assert position.tax_cost == _d(1000)
        assert position.sales == []
        [travelling] = report.unsettled_switches
        assert travelling.status == TaxSwitchStatus.IN_TRANSIT
        assert (travelling.isin, travelling.left_on) == (A, date(2022, 1, 10))
        assert travelling.units == _d(150)
        assert travelling.history_complete is True
        assert travelling.tax_cost == _d(2000)
        assert travelling.unrealized_tax_gain == _d(1750)
        assert lots(travelling) == [
            ("2020-01-10", 100, 1000),
            ("2021-01-10", 50, 1000),
        ]

    def test_nothing_is_left_once_it_arrives(self):
        arrival = fund(TxType.TRANSFER_IN, B, "2022-01-22", 300, 3750)

        report = build_tax_cost(
            [*TWO_BUYS, self.LEAVING, arrival],
            [held(A, 50, 1300), held(B, 300, 4000)],
            date(2022, 1, 24),
        )

        assert report.unsettled_switches == []
        assert [p.tax_cost for p in report.positions] == [_d(1000), _d(2000)]

    def test_after_two_weeks_the_destination_is_unknown(self):
        [left] = unsettled(
            [*TWO_BUYS, self.LEAVING], held(A, 50, 1300), today="2022-01-25"
        )

        assert left.status == TaxSwitchStatus.DESTINATION_UNKNOWN
        assert left.tax_cost == _d(2000)

    def test_in_transit_without_a_reliable_cost(self):
        [travelling] = unsettled(
            [*TWO_BUYS, self.LEAVING], held(A, 80, 1300), today="2022-01-12"
        )

        assert_no_cost(travelling, TaxCostIssue.INCOMPLETE_ORIGIN)
        assert lots(travelling) == [(None, 150, None)]

    def test_one_arrival_that_fits_two_exits_settles_neither(self):
        txs = [
            fund(TxType.BUY, A, "2020-01-10", 100, 1000),
            fund(TxType.BUY, B, "2021-01-10", 100, 2000),
            fund(TxType.TRANSFER_OUT, A, "2022-01-10", 100, 2500),
            fund(TxType.TRANSFER_OUT, B, "2022-01-11", 100, 2500),
            fund(TxType.TRANSFER_IN, C, "2022-01-14", 10, 2500),
        ]

        report = build_tax_cost(txs, [held(C, 10, 2500)], date(2022, 1, 15))

        assert_no_cost(report.positions[0], TaxCostIssue.AMBIGUOUS_SWITCH)
        assert [(s.isin, s.status, s.tax_cost) for s in report.unsettled_switches] == [
            (A, TaxSwitchStatus.AMBIGUOUS_DESTINATION, _d(1000)),
            (B, TaxSwitchStatus.AMBIGUOUS_DESTINATION, _d(2000)),
        ]

    def test_stock_moving_to_another_broker_without_amount(self):
        txs = [
            stock(TxType.BUY, "STOCK-A", "2020-01-10", 10, 100),
            stock(TxType.TRANSFER_OUT, "STOCK-A", "2022-01-10", 10, 0),
        ]

        [travelling] = unsettled(txs, today="2022-01-12")

        assert travelling.tax_cost == _d(100)
        assert travelling.amount is None
        assert travelling.unrealized_tax_gain is None


class TestPairing:
    def _pairs(self, txs):
        return [(p.outgoing.isin, p.incoming.isin) for p in pair_switches(txs).pairs]

    def test_dates_too_far_apart(self):
        assert self._pairs(switch(A, "2022-01-01", 1, B, "2022-01-16", 1, 500)) == []

    @pytest.mark.parametrize(
        "leaves, arrives",
        [
            (TxType.TRANSFER_OUT, TxType.TRANSFER_IN),
            (TxType.SWITCH_FROM, TxType.SWITCH_TO),
        ],
    )
    def test_the_money_can_travel_for_two_weeks(self, leaves, arrives):
        txs = [
            fund(leaves, A, "2022-01-01", 1, 500),
            fund(arrives, B, "2022-01-15", 1, 500),
        ]

        assert self._pairs(txs) == [(A, B)]

    def test_subscription_well_before_the_redemption(self):
        assert self._pairs(switch(A, "2022-01-05", 1, B, "2022-01-02", 1, 500)) == []

    def test_an_extra_leg_makes_it_ambiguous(self):
        txs = [
            *switch(A, "2022-01-01", 1, B, "2022-01-03", 1, 500),
            fund(TxType.TRANSFER_OUT, C, "2022-01-02", 1, 500),
        ]

        pairing = pair_switches(txs)

        assert pairing.pairs == []
        assert len(pairing.ambiguous) == 3

    def test_stocks_cannot_defer_into_another_security(self):
        txs = [
            stock(TxType.TRANSFER_OUT, "STOCK-A", "2022-01-01", 1, 500),
            stock(TxType.TRANSFER_IN, "STOCK-B", "2022-01-01", 1, 500),
        ]

        assert self._pairs(txs) == []

    def test_pension_plans_do_not_mix_with_funds(self):
        txs = [
            TWO_BUYS[0],
            fund(
                TxType.TRANSFER_OUT, C, "2021-02-01", 9, 1500,
                fund_type=FundType.PENSION_FUND,
            ),
            *switch(A, "2021-02-01", 100, B, "2021-02-01", 50, 1500),
        ]  # fmt: skip

        assert one(txs, held(B, 50, 1500)).tax_cost == _d(1000)


def test_lot_dates_are_plain_dates():
    position = one([TWO_BUYS[0]], held(A, 100, 1500))

    assert type(position.lots[0].acquired) is date
