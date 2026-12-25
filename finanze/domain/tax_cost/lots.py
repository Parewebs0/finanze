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
from datetime import date
from enum import Enum
from typing import Optional
from uuid import UUID

from domain.dezimal import Dezimal
from domain.global_position import FundType, ProductType
from domain.tax_cost.switches import (
    OUTGOING_LEG,
    SwitchPairing,
    isin_of,
    pair_switches,
    unit_tolerance,
    units_of,
)
from domain.transactions import BaseInvestmentTx, FundTx, StockTx, TxType

ZERO = Dezimal(0)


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


@dataclass(frozen=True)
class _Lot:
    units: Dezimal
    # Purchase day, or the last day it may have been when there is no cost
    day: date
    currency: str
    cost: Optional[Dezimal] = None
    issues: frozenset[TaxCostIssue] = frozenset()

    def take(self, units: Dezimal) -> "_Lot":
        cost = None if self.cost is None else self.cost * units / self.units
        return replace(self, units=units, cost=cost)


def _total(lots: list[_Lot]) -> Dezimal:
    return sum((lot.units for lot in lots), ZERO)


def _cost(lots: list[_Lot], currency: str) -> Optional[Dezimal]:
    if any(lot.cost is None or lot.currency != currency for lot in lots):
        return None
    return sum((lot.cost for lot in lots), ZERO)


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
        self.lots.sort(key=lambda lot: (lot.cost is not None, lot.day))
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
            lot = self.lots.pop(0)
            if lot.units > units:
                self.lots.insert(0, lot.take(lot.units - units))
                lot = lot.take(units)
            taken.append(lot)
            units -= lot.units
        return taken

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
        issues = frozenset().union(*(lot.issues for lot in mixed))
        self.lots = [
            _Lot(
                _total(mixed),
                horizon,
                unknown[0].currency,
                issues=issues | {TaxCostIssue.UNKNOWN_ORDER},
            )
        ] + [lot for lot in self.lots if lot.cost is not None and lot.day >= horizon]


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
        self._paired_outgoing = {id(p.outgoing) for p in self._pairs.values()}
        self._ambiguous = pairing.ambiguous
        self._moving: dict[int, list[_Lot]] = {}

    def run(self) -> None:
        by_day: dict[date, list[BaseInvestmentTx]] = defaultdict(list)
        for tx in self._txs:
            by_day[self._day(tx)].append(tx)
        for day in sorted(by_day):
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
        pending = sorted(txs, key=lambda tx: _RANK.get(tx.type, 2))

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
            taken = self._checked(tx, pool.take(units, day, tx.currency), day)
            if tx.type in _SOLD:
                self.sales[isin_of(tx)].append(_sale(tx, units, day, taken))
            elif id(tx) in self._paired_outgoing:
                self._moving[id(tx)] = taken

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
            replace(lot, units=lot.units * ratio, issues=lot.issues | extra)
            for lot in lots
        ]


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
    return _Lot(units, day, tx.currency, cost)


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


def build_tax_positions(
    txs: list[BaseInvestmentTx], holdings: list[Holding]
) -> list[TaxPosition]:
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
    return [
        _position(
            group,
            engine.pools[isin].lots if isin in engine.pools else [],
            engine.sales.get(isin, []),
        )
        for isin, group in groups.items()
    ]
