"""Spanish tax cost of the current funds and stocks, with FIFO lots.

- Shares of the same ISIN are one pool, whatever broker holds them.
- A sale uses the oldest lots first.
- A switch between funds is not a sale: the lots move to the new fund with their
  original date and cost, and only the number of units changes.

Units whose purchase is not known become lots without cost. They are never
valued, and no total is given for a position that still has them.

A gap also reaches the funds the units went to: if an old purchase is missing,
the lots that seemed to leave first are not the ones that did. The history is
therefore replayed twice, first to find the gaps and then to stop trusting what
left a security while it had one.
"""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from enum import Enum
from typing import Optional
from uuid import UUID

from domain.dezimal import Dezimal
from domain.global_position import FundType, ProductType
from domain.tax_cost.switches import (
    MAX_DAYS,
    OUTGOING_LEG,
    SwitchPairing,
    isin_of,
    pair_switches,
    unit_tolerance,
    units_of,
)
from domain.transactions import BaseInvestmentTx, FundTx, StockTx, TxType

ZERO = Dezimal(0)
PRICE_ROUNDING = Dezimal("0.001")


class TaxCostIssue(str, Enum):
    # The transactions explain fewer units than the ones held
    UNITS_NOT_IN_HISTORY = "UNITS_NOT_IN_HISTORY"
    # The transactions leave more units than the ones held: an exit is missing
    UNITS_ABOVE_POSITION = "UNITS_ABOVE_POSITION"
    # Units left in a switch before their purchase was known
    PURCHASE_NOT_IN_HISTORY = "PURCHASE_NOT_IN_HISTORY"
    # Units came from a security whose own history has a gap
    INCOMPLETE_ORIGIN = "INCOMPLETE_ORIGIN"
    # Units arrived from a switch or transfer whose origin is not known
    SWITCH_WITHOUT_ORIGIN = "SWITCH_WITHOUT_ORIGIN"
    # Several switches fit each other and the data does not tell them apart
    AMBIGUOUS_SWITCH = "AMBIGUOUS_SWITCH"
    # Both legs were paired with slightly different amounts
    APPROXIMATE_SWITCH = "APPROXIMATE_SWITCH"
    # Known and unknown purchases were mixed when some units left
    UNKNOWN_ORDER = "UNKNOWN_ORDER"
    # Several operations of the same day fit in any order, and each order gives a
    # different cost to every destination
    SAME_DAY_ORDER = "SAME_DAY_ORDER"
    # Only part of the lots bought on one day left, shared out in proportion
    SAME_DAY_PURCHASES = "SAME_DAY_PURCHASES"
    # Purchase recorded without an amount
    PURCHASE_WITHOUT_AMOUNT = "PURCHASE_WITHOUT_AMOUNT"
    # Rights, exchanges and other corporate actions
    UNSUPPORTED_OPERATION = "UNSUPPORTED_OPERATION"
    CURRENCY_MISMATCH = "CURRENCY_MISMATCH"
    # Amounts are not in euros, taxes need the exchange rate of each day
    NOT_IN_EUROS = "NOT_IN_EUROS"
    NO_ISIN = "NO_ISIN"


@dataclass(frozen=True)
class Holding:
    isin: str
    name: str
    product_type: ProductType
    units: Dezimal
    market_value: Dezimal
    currency: str
    entity_id: UUID


@dataclass(frozen=True)
class TaxLot:
    units: Dezimal
    currency: str
    # Both missing when the purchase is not known
    acquired: Optional[date] = None
    cost: Optional[Dezimal] = None


@dataclass(frozen=True)
class TaxSale:
    date: date
    units: Dezimal
    # After selling fees
    net_proceeds: Dezimal
    # Both missing when some of the units sold have no known cost
    tax_cost: Optional[Dezimal] = None
    tax_gain: Optional[Dezimal] = None


@dataclass
class TaxPosition:
    isin: str
    name: str
    product_type: ProductType
    entity_ids: list[UUID]
    currency: str
    units: Dezimal
    history_complete: bool
    # Missing when the holdings are in several currencies
    market_value: Optional[Dezimal] = None
    # Only with a complete history
    tax_cost: Optional[Dezimal] = None
    unrealized_tax_gain: Optional[Dezimal] = None
    units_without_cost: Optional[Dezimal] = None
    issues: list[TaxCostIssue] = field(default_factory=list)
    lots: list[TaxLot] = field(default_factory=list)
    sales: list[TaxSale] = field(default_factory=list)


class TaxSwitchStatus(str, Enum):
    # Left a few days ago, the arrival is not recorded yet
    IN_TRANSIT = "IN_TRANSIT"
    # Too old to be on its way: it went to an entity Finanze does not know, or
    # the arrival is missing
    DESTINATION_UNKNOWN = "DESTINATION_UNKNOWN"
    # Several arrivals fit. They are among the positions, without cost
    AMBIGUOUS_DESTINATION = "AMBIGUOUS_DESTINATION"


@dataclass
class TaxSwitch:
    """Units that left a security and have no known arrival."""

    isin: str
    name: str
    product_type: ProductType
    entity_id: UUID
    status: TaxSwitchStatus
    left_on: date
    # Of the security they left
    units: Dezimal
    currency: str
    history_complete: bool
    # Missing when the entity does not report it
    amount: Optional[Dezimal] = None
    # Only with a complete history
    tax_cost: Optional[Dezimal] = None
    unrealized_tax_gain: Optional[Dezimal] = None
    issues: list[TaxCostIssue] = field(default_factory=list)
    lots: list[TaxLot] = field(default_factory=list)


@dataclass
class TaxCostReport:
    positions: list[TaxPosition] = field(default_factory=list)
    # Never part of the positions
    unsettled_switches: list[TaxSwitch] = field(default_factory=list)


@dataclass(frozen=True)
class _Lot:
    units: Dezimal
    # Purchase day, or the last day it may have been when there is no cost
    day: date
    currency: str
    cost: Optional[Dezimal] = None
    issues: frozenset[TaxCostIssue] = frozenset()
    # Tells apart purchases of the same day, when the entity gives the time
    moment: datetime = datetime.min
    # Day a switch brought it into the pool
    arrived: Optional[date] = None

    def take(self, units: Dezimal) -> "_Lot":
        cost = None if self.cost is None else self.cost * units / self.units
        return replace(self, units=units, cost=cost)

    def flagged(self, issue: TaxCostIssue) -> "_Lot":
        return replace(self, issues=self.issues | {issue})


def _lot_order(lot: _Lot) -> tuple[bool, date, datetime]:
    return lot.cost is not None, lot.day, lot.moment


def _forget(lots: list[_Lot], day: date, issue: TaxCostIssue) -> _Lot:
    """Joins lots into one without cost, bought at the latest on that day."""
    issues = frozenset().union(*(lot.issues for lot in lots))
    return _Lot(_total(lots), day, lots[0].currency, issues=issues | {issue})


def _total(lots: list[_Lot]) -> Dezimal:
    return sum((lot.units for lot in lots), ZERO)


def _cost(lots: list[_Lot], currency: str) -> Optional[Dezimal]:
    if any(lot.cost is None or lot.currency != currency for lot in lots):
        return None
    return sum((lot.cost for lot in lots), ZERO)


def _cost_alike(lots: list[_Lot]) -> bool:
    """Whether it makes no difference which of these lots leaves first."""
    if any(lot.cost is None for lot in lots):
        return False
    costs = [lot.cost / lot.units for lot in lots]
    return max(costs) - min(costs) <= max(costs) * PRICE_ROUNDING


class _Pool:
    """Lots of one ISIN."""

    def __init__(self):
        self.lots: list[_Lot] = []
        self.added = ZERO
        self.last_shortage: Optional[date] = None

    def add(self, lots: list[_Lot]) -> None:
        self.lots.extend(lot for lot in lots if lot.units > 0)
        self.added += _total(lots)

    def split(self, ratio: Dezimal) -> None:
        self.lots = [replace(lot, units=lot.units * ratio) for lot in self.lots]

    def take(self, units: Dezimal, day: date, currency: str) -> list[_Lot]:
        """Removes the oldest units. What the pool cannot cover has no cost."""
        self._merge_unordered(units)
        self._merge_same_day_arrivals(units, day)
        self.lots.sort(key=_lot_order)
        available = _total(self.lots)
        if units >= available - unit_tolerance(units):
            taken, self.lots = self.lots, []
            missing = units - available
            if missing > unit_tolerance(units):
                self.last_shortage = day
                taken.append(
                    _Lot(
                        missing,
                        day,
                        currency,
                        issues=frozenset({TaxCostIssue.PURCHASE_NOT_IN_HISTORY}),
                    )
                )
            return taken
        taken = []
        while units > 0:
            first = _lot_order(self.lots[0])
            group = [lot for lot in self.lots if _lot_order(lot) == first]
            if (
                self.lots[0].cost is not None
                and _total(group) > units
                and not _cost_alike(group)
            ):
                # Bought at once at different prices: none of them is older
                ratio = units / _total(group)
                group = [lot.flagged(TaxCostIssue.SAME_DAY_PURCHASES) for lot in group]
                self.lots[: len(group)] = [
                    lot.take(lot.units * (1 - ratio)) for lot in group
                ]
                return taken + [lot.take(lot.units * ratio) for lot in group]
            lot = self.lots.pop(0)
            if lot.units > units:
                self.lots.insert(0, lot.take(lot.units - units))
                lot = lot.take(units)
            taken.append(lot)
            units -= lot.units
        return taken

    def _merge_same_day_arrivals(self, units: Dezimal, day: date) -> None:
        """Lots brought by a switch may be older than the ones already here. If
        some units leave that same day, they may have left before the arrival."""
        others = [lot for lot in self.lots if lot.arrived != day]
        if len(others) == len(self.lots) or units > _total(others):
            return
        arrived = [lot for lot in self.lots if lot.arrived == day]
        if min(map(_lot_order, arrived)) >= max(map(_lot_order, others)):
            return
        self.lots = [_forget(self.lots, day, TaxCostIssue.SAME_DAY_ORDER)]

    def _merge_unordered(self, units: Dezimal) -> None:
        """Units without a date may be older or newer than a known lot, so when
        only some of them leave there is no telling which ones stay."""
        unknown = [lot for lot in self.lots if lot.cost is None]
        if not unknown:
            return
        horizon = max(lot.day for lot in unknown)
        mixed = [lot for lot in self.lots if lot.cost is None or lot.day < horizon]
        if len(mixed) == len(unknown) or units >= _total(mixed):
            return
        self.lots = [_forget(mixed, horizon, TaxCostIssue.UNKNOWN_ORDER)] + [
            lot for lot in self.lots if lot.cost is not None and lot.day >= horizon
        ]


_SOLD = {TxType.SELL}
_LEFT = set(OUTGOING_LEG.values()) | {TxType.SWAP_FROM}
_ARRIVED = set(OUTGOING_LEG)
_UNSUPPORTED = {TxType.SWAP_TO, TxType.RIGHT_ISSUE, TxType.SUBSCRIPTION}
_ADDS = {TxType.BUY} | _ARRIVED | _UNSUPPORTED
_REMOVES = _SOLD | _LEFT
_RANK = {TxType.SPLIT: 0, TxType.BUY: 1}


@dataclass(frozen=True)
class _Gaps:
    # Purchases are missing: exits up to that day used unknown lots
    missing_until: dict[str, date] = field(default_factory=dict)
    # Exits are missing: only those that emptied the pool are certain
    missing_exits: frozenset[str] = frozenset()


class _Engine:
    def __init__(
        self, txs: list[BaseInvestmentTx], pairing: SwitchPairing, gaps: _Gaps
    ):
        self.pools: dict[str, _Pool] = defaultdict(_Pool)
        self.sales: dict[str, list[TaxSale]] = defaultdict(list)
        self.unsettled: list[tuple[BaseInvestmentTx, list[_Lot]]] = []
        self._gaps = gaps
        # Changing custodian does not touch the pool of the ISIN
        custody = {
            id(leg)
            for pair in pairing.pairs
            if pair.is_custody_move
            for leg in (pair.incoming, pair.outgoing)
        }
        self._txs = [tx for tx in txs if id(tx) not in custody]
        self._pairs = {
            id(pair.incoming): pair
            for pair in pairing.pairs
            if not pair.is_custody_move
        }
        self._paired_outgoing = {
            id(p.outgoing): isin_of(p.incoming) for p in self._pairs.values()
        }
        self._ambiguous = pairing.ambiguous
        # Exits of a security whose order that day is not known
        self._tied: dict[int, list[BaseInvestmentTx]] = {}
        self._order_matters: dict[int, bool] = {}
        self._moving: dict[int, list[_Lot]] = {}

    def run(self) -> None:
        by_day: dict[date, list[BaseInvestmentTx]] = defaultdict(list)
        for tx in self._txs:
            by_day[self._day(tx)].append(tx)
        for day in sorted(by_day):
            self._find_tied_exits(by_day[day])
            split_today: set[str] = set()
            for tx in self._in_order(by_day[day]):
                if tx.type == TxType.SPLIT:
                    # Every broker holding the security records the same split
                    if isin_of(tx) in split_today:
                        continue
                    split_today.add(isin_of(tx))
                self._apply(tx, day)

    def _day(self, tx: BaseInvestmentTx) -> date:
        pair = self._pairs.get(id(tx))
        day = tx.date.date()
        # A subscription dated before its redemption waits for it
        return max(day, pair.outgoing.date.date()) if pair else day

    def _in_order(self, txs: list[BaseInvestmentTx]) -> Iterator[BaseInvestmentTx]:
        """Within a day units arrive before leaving, following chained switches."""
        pending = sorted(
            txs, key=lambda tx: (_RANK.get(tx.type, 2), *_exit_order(tx, txs))
        )

        def is_ready(tx: BaseInvestmentTx) -> bool:
            if tx.type in _REMOVES:
                return not any(
                    other.type in _ADDS and isin_of(other) == isin_of(tx)
                    for other in pending
                )
            pair = self._pairs.get(id(tx))
            return pair is None or all(other is not pair.outgoing for other in pending)

        while pending:
            tx = next((tx for tx in pending if is_ready(tx)), None)
            if tx is None:
                # Funds switched into each other on the same day
                tx = next(tx for tx in pending if tx.type in _REMOVES)
            pending = [other for other in pending if other is not tx]
            yield tx

    def _find_tied_exits(self, txs: list[BaseInvestmentTx]) -> None:
        tied: dict[tuple, list[BaseInvestmentTx]] = defaultdict(list)
        for tx in txs:
            if tx.type in _REMOVES and units_of(tx) > 0:
                tied[(isin_of(tx), *_exit_order(tx, txs))].append(tx)
        for exits in tied.values():
            # With one destination the total is the same in any order
            if len({self._destination(tx) for tx in exits}) > 1:
                self._tied.update({id(tx): exits for tx in exits})

    def _destination(self, tx: BaseInvestmentTx) -> str:
        if tx.type in _SOLD:
            return "SOLD"
        return self._paired_outgoing.get(id(tx), str(id(tx)))

    def _exit(self, tx: BaseInvestmentTx, units: Dezimal, day: date) -> list[_Lot]:
        pool = self.pools[isin_of(tx)]
        exits = self._tied.get(id(tx), [])
        if exits and id(tx) not in self._order_matters:
            probe = _Pool()
            probe.lots = list(pool.lots)
            lots = probe.take(sum(map(units_of, exits), ZERO), day, tx.currency)
            is_alike = len({lot.day for lot in lots}) == 1 and _cost_alike(lots)
            self._order_matters.update({id(other): not is_alike for other in exits})
        taken = self._checked(tx, pool.take(units, day, tx.currency), day)
        if self._order_matters.get(id(tx)):
            return [_forget(taken, day, TaxCostIssue.SAME_DAY_ORDER)]
        return taken

    def _apply(self, tx: BaseInvestmentTx, day: date) -> None:
        pool = self.pools[isin_of(tx)]
        units = units_of(tx)
        if tx.type == TxType.SPLIT:
            if tx.split_ratio is not None and tx.split_ratio > 0:
                pool.split(tx.split_ratio)
        elif units <= 0:
            # Nothing to add or remove: the units held will not match later
            return
        elif tx.type == TxType.BUY:
            pool.add([_purchase(tx, units, day)])
        elif tx.type in _UNSUPPORTED:
            pool.add([_unknown(tx, units, day, TaxCostIssue.UNSUPPORTED_OPERATION)])
        elif tx.type in _ARRIVED:
            pool.add(self._arrival(tx, units, day))
        elif tx.type in _REMOVES:
            taken = self._exit(tx, units, day)
            if tx.type in _SOLD:
                self.sales[isin_of(tx)].append(_sale(tx, units, day, taken))
            elif id(tx) in self._paired_outgoing:
                self._moving[id(tx)] = taken
            elif tx.type in OUTGOING_LEG.values():
                self.unsettled.append((tx, taken))

    def _checked(
        self, tx: BaseInvestmentTx, taken: list[_Lot], day: date
    ) -> list[_Lot]:
        isin = isin_of(tx)
        until = self._gaps.missing_until.get(isin)
        emptied = not self.pools[isin].lots
        # The exit that ran short took everything, so its known lots did leave
        ran_short = any(
            TaxCostIssue.PURCHASE_NOT_IN_HISTORY in lot.issues and lot.day == day
            for lot in taken
        )
        if (until is None or day > until or (day == until and ran_short)) and (
            isin not in self._gaps.missing_exits or emptied
        ):
            return taken
        return [_unknown(tx, _total(taken), day, TaxCostIssue.INCOMPLETE_ORIGIN)]

    def _arrival(self, tx: BaseInvestmentTx, units: Dezimal, day: date) -> list[_Lot]:
        pair = self._pairs.get(id(tx))
        if pair is None:
            issue = (
                TaxCostIssue.AMBIGUOUS_SWITCH
                if id(tx) in self._ambiguous
                else TaxCostIssue.SWITCH_WITHOUT_ORIGIN
            )
            return [_unknown(tx, units, day, issue)]
        lots = self._moving.pop(id(pair.outgoing))
        ratio = units / _total(lots)
        extra = frozenset() if pair.exact else {TaxCostIssue.APPROXIMATE_SWITCH}
        return [
            replace(
                lot,
                units=lot.units * ratio,
                issues=lot.issues | extra,
                arrived=day,
            )
            for lot in lots
        ]


def _exit_order(
    tx: BaseInvestmentTx, txs: list[BaseInvestmentTx]
) -> tuple[datetime, datetime]:
    moment = _moment(tx.date)
    # The day it was requested only helps when every operation has it
    if any(other.order_date is None for other in txs if isin_of(other) == isin_of(tx)):
        return moment, moment
    return moment, _moment(tx.order_date)


def _moment(value: datetime) -> datetime:
    # Some entities give the time zone and others do not
    return value.replace(tzinfo=None)


def _find_gaps(pools: dict[str, _Pool], held: dict[str, Dezimal]) -> _Gaps:
    missing_until: dict[str, date] = {}
    missing_exits = set()
    for isin, pool in pools.items():
        units = held.get(isin, ZERO)
        gap = units - _total(pool.lots)
        # Rounding adds up with every unit traded, not only with those left
        tolerance = unit_tolerance(max(units, pool.added))
        if gap > tolerance:
            missing_until[isin] = date.max
        elif pool.last_shortage is not None:
            # Later exits are fine: by then every missing unit was gone
            missing_until[isin] = pool.last_shortage
        if -gap > tolerance:
            missing_exits.add(isin)
    return _Gaps(missing_until, frozenset(missing_exits))


def _is_taxed(tx: BaseInvestmentTx) -> bool:
    if not isinstance(tx, (FundTx, StockTx)) or not isin_of(tx):
        return False
    # Pension plans have no capital gains, they are taxed as income when paid
    return getattr(tx, "fund_type", None) != FundType.PENSION_FUND


def _unknown(
    tx: BaseInvestmentTx, units: Dezimal, day: date, issue: TaxCostIssue
) -> _Lot:
    return _Lot(units, day, tx.currency, issues=frozenset({issue}))


def _purchase(tx: BaseInvestmentTx, units: Dezimal, day: date) -> _Lot:
    cost = ZERO
    if tx.amount > 0:
        cost = tx.amount + (tx.fees or ZERO)
    elif tx.net_amount:
        cost = tx.net_amount
    if cost <= 0:
        return _unknown(tx, units, day, TaxCostIssue.PURCHASE_WITHOUT_AMOUNT)
    return _Lot(units, day, tx.currency, cost, moment=_moment(tx.date))


def _sale(
    tx: BaseInvestmentTx, units: Dezimal, day: date, taken: list[_Lot]
) -> TaxSale:
    proceeds = tx.amount - (tx.fees or ZERO)
    cost = _cost(taken, tx.currency)
    return TaxSale(
        date=day,
        units=units,
        net_proceeds=round(proceeds, 2),
        tax_cost=None if cost is None else round(cost, 2),
        tax_gain=None if cost is None else round(proceeds - cost, 2),
    )


def _output_lots(lots: list[_Lot]) -> list[TaxLot]:
    known: dict[tuple[date, str], list[_Lot]] = defaultdict(list)
    unknown: dict[str, list[_Lot]] = defaultdict(list)
    for lot in lots:
        if lot.cost is None:
            unknown[lot.currency].append(lot)
        else:
            known[(lot.day, lot.currency)].append(lot)
    return [
        TaxLot(
            units=round(_total(group), 6),
            currency=currency,
            acquired=day,
            cost=round(sum((lot.cost for lot in group), ZERO), 2),
        )
        for (day, currency), group in sorted(known.items())
    ] + [
        TaxLot(units=round(_total(group), 6), currency=currency)
        for currency, group in unknown.items()
    ]


def _position(
    holdings: list[Holding], lots: list[_Lot], sales: list[TaxSale]
) -> TaxPosition:
    first = holdings[0]
    units = sum((h.units for h in holdings), ZERO)
    market_value = None
    if all(h.currency == first.currency for h in holdings):
        market_value = round(sum((h.market_value for h in holdings), ZERO), 2)
    explained = _total(lots)
    known = _total([lot for lot in lots if lot.cost is not None])

    issues = set().union(*(lot.issues for lot in lots))
    if not first.isin:
        issues.add(TaxCostIssue.NO_ISIN)
    if units - explained > unit_tolerance(units):
        issues.add(TaxCostIssue.UNITS_NOT_IN_HISTORY)
    elif explained - units > unit_tolerance(units):
        issues.add(TaxCostIssue.UNITS_ABOVE_POSITION)
    if any(item.currency != first.currency for item in [*holdings, *lots]):
        issues.add(TaxCostIssue.CURRENCY_MISMATCH)

    # The other issues always leave units without cost
    blocking = {
        TaxCostIssue.UNITS_NOT_IN_HISTORY,
        TaxCostIssue.UNITS_ABOVE_POSITION,
        TaxCostIssue.CURRENCY_MISMATCH,
        TaxCostIssue.NO_ISIN,
    }
    cost = None if issues & blocking else _cost(lots, first.currency)
    if first.currency != "EUR":
        issues.add(TaxCostIssue.NOT_IN_EUROS)
    missing = units - known
    return TaxPosition(
        isin=first.isin,
        name=first.name,
        product_type=first.product_type,
        entity_ids=list(dict.fromkeys(h.entity_id for h in holdings)),
        currency=first.currency,
        units=round(units, 6),
        market_value=market_value,
        history_complete=cost is not None,
        tax_cost=None if cost is None else round(cost, 2),
        unrealized_tax_gain=None if cost is None else round(market_value - cost, 2),
        units_without_cost=round(missing, 6)
        if cost is None and missing > unit_tolerance(units)
        else None,
        issues=sorted(issues, key=lambda issue: issue.value),
        lots=_output_lots(lots),
        sales=sales,
    )


def _unsettled_switch(
    tx: BaseInvestmentTx, taken: list[_Lot], is_ambiguous: bool, today: date
) -> TaxSwitch:
    left_on = tx.date.date()
    status = TaxSwitchStatus.DESTINATION_UNKNOWN
    if is_ambiguous:
        status = TaxSwitchStatus.AMBIGUOUS_DESTINATION
    elif today - left_on <= timedelta(days=MAX_DAYS):
        status = TaxSwitchStatus.IN_TRANSIT
    issues = set().union(*(lot.issues for lot in taken))
    if any(lot.currency != tx.currency for lot in taken):
        issues.add(TaxCostIssue.CURRENCY_MISMATCH)
    if tx.currency != "EUR":
        issues.add(TaxCostIssue.NOT_IN_EUROS)
    cost = _cost(taken, tx.currency)
    # Entities moving stocks to another broker often report no amount
    amount = tx.amount if tx.amount > 0 else None
    return TaxSwitch(
        isin=isin_of(tx),
        name=tx.name,
        product_type=tx.product_type,
        entity_id=tx.entity.id,
        status=status,
        left_on=left_on,
        units=round(units_of(tx), 6),
        currency=tx.currency,
        history_complete=cost is not None,
        amount=None if amount is None else round(amount, 2),
        tax_cost=None if cost is None else round(cost, 2),
        unrealized_tax_gain=None
        if cost is None or amount is None
        else round(amount - cost, 2),
        issues=sorted(issues, key=lambda issue: issue.value),
        lots=_output_lots(taken),
    )


def build_tax_cost(
    txs: list[BaseInvestmentTx], holdings: list[Holding], today: date
) -> TaxCostReport:
    groups: dict[str, list[Holding]] = defaultdict(list)
    for index, holding in enumerate(holdings):
        if holding.units <= 0:
            continue
        isin = isin_of(holding)
        # Without an ISIN nothing says that two holdings are the same security
        groups[isin or f"#{index}"].append(replace(holding, isin=isin))

    txs = [tx for tx in txs if _is_taxed(tx)]
    pairing = pair_switches(txs)
    draft = _Engine(txs, pairing, _Gaps())
    draft.run()
    held = {isin: sum((h.units for h in g), ZERO) for isin, g in groups.items()}
    engine = _Engine(txs, pairing, _find_gaps(draft.pools, held))
    engine.run()
    return TaxCostReport(
        positions=[
            _position(
                group,
                engine.pools[isin].lots if isin in engine.pools else [],
                engine.sales.get(isin, []),
            )
            for isin, group in groups.items()
        ],
        unsettled_switches=[
            _unsettled_switch(tx, taken, id(tx) in pairing.ambiguous, today)
            for tx, taken in engine.unsettled
        ],
    )
