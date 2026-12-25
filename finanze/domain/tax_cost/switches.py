"""Finds which redemption paid for each subscription of a fund switch.

No broker stores the link between both legs, so it is deduced from the amount
and the dates. When more than one pairing fits, none is chosen.
"""

from collections import defaultdict
from dataclasses import dataclass
from typing import Callable, Iterable

from domain.dezimal import Dezimal
from domain.transactions import BaseInvestmentTx, FundTx, TxType

OUTGOING_LEG = {
    TxType.SWITCH_TO: TxType.SWITCH_FROM,
    TxType.TRANSFER_IN: TxType.TRANSFER_OUT,
}
# Same limit and tolerance the gains timeline uses: the money can spend days out
# of both funds
MAX_DAYS = 14
AMOUNT_TOLERANCE = Dezimal("0.02")
# Some brokers date the subscription the day before the redemption
MAX_DAYS_EARLY = 1
CENTS = Dezimal("0.02")

_Rule = Callable[[BaseInvestmentTx, BaseInvestmentTx], bool]


@dataclass(frozen=True)
class SwitchPair:
    incoming: BaseInvestmentTx
    outgoing: BaseInvestmentTx
    exact: bool

    @property
    def is_custody_move(self) -> bool:
        return isin_of(self.incoming) == isin_of(self.outgoing)


@dataclass(frozen=True)
class SwitchPairing:
    pairs: list[SwitchPair]
    # id() of the legs with several possible partners
    ambiguous: set[int]


def isin_of(item) -> str:
    return (getattr(item, "isin", None) or "").strip().upper()


def units_of(tx: BaseInvestmentTx) -> Dezimal:
    return abs(getattr(tx, "shares", None) or Dezimal(0))


def unit_tolerance(units: Dezimal) -> Dezimal:
    """Brokers round traded units more than held ones."""
    return min(max(Dezimal("0.001"), units * Dezimal("0.0001")), units / 100)


def _could_pair(incoming: BaseInvestmentTx, outgoing: BaseInvestmentTx) -> bool:
    if OUTGOING_LEG[incoming.type] != outgoing.type:
        return False
    days = (incoming.date.date() - outgoing.date.date()).days
    return -MAX_DAYS_EARLY <= days <= MAX_DAYS


def _account(tx: BaseInvestmentTx) -> tuple:
    return tx.entity.id, tx.entity_account_id


def _same_security(incoming: BaseInvestmentTx, outgoing: BaseInvestmentTx) -> bool:
    """The same security moved to another custodian."""
    units = units_of(outgoing)
    return (
        _account(incoming) != _account(outgoing)
        and isin_of(incoming) == isin_of(outgoing)
        and units > 0
        and abs(units_of(incoming) - units) <= unit_tolerance(units)
    )


def _is_fund_switch(incoming: BaseInvestmentTx, outgoing: BaseInvestmentTx) -> bool:
    # Only funds can defer the gain when moving into a different security
    return (
        isinstance(incoming, FundTx)
        and isinstance(outgoing, FundTx)
        and isin_of(incoming) != isin_of(outgoing)
        and incoming.currency == outgoing.currency
        and incoming.amount > 0
        and outgoing.amount > 0
    )


def _same_amount(incoming: BaseInvestmentTx, outgoing: BaseInvestmentTx) -> bool:
    return (
        _is_fund_switch(incoming, outgoing)
        and abs(incoming.amount - outgoing.amount) <= CENTS
    )


def _similar_amount(incoming: BaseInvestmentTx, outgoing: BaseInvestmentTx) -> bool:
    return _is_fund_switch(incoming, outgoing) and abs(
        incoming.amount - outgoing.amount
    ) <= AMOUNT_TOLERANCE * max(incoming.amount, outgoing.amount)


def _components(edges: dict[int, set[int]]) -> Iterable[tuple[set[int], set[int]]]:
    """Groups of incoming and outgoing legs connected by some possible pairing."""
    by_outgoing: dict[int, set[int]] = defaultdict(set)
    for incoming, candidates in edges.items():
        for outgoing in candidates:
            by_outgoing[outgoing].add(incoming)
    seen: set[int] = set()
    for start in edges:
        if start in seen:
            continue
        incomings, outgoings, queue = {start}, set(), [start]
        while queue:
            for outgoing in edges[queue.pop()] - outgoings:
                outgoings.add(outgoing)
                fresh = by_outgoing[outgoing] - incomings
                incomings |= fresh
                queue.extend(fresh)
        seen |= incomings
        yield incomings, outgoings


def _only_pairing(
    incomings: set[int], outgoings: set[int], edges: dict[int, set[int]]
) -> list[tuple[int, int]] | None:
    """The pairing that uses every leg, or None unless exactly one exists."""
    if len(incomings) != len(outgoings):
        return None
    left = {i: set(edges[i]) for i in incomings}
    found = []
    while left:
        # A unique complete pairing always leaves some leg with a single option
        incoming = next((i for i, options in left.items() if len(options) == 1), None)
        if incoming is None:
            return None
        outgoing = left.pop(incoming).pop()
        found.append((incoming, outgoing))
        for options in left.values():
            options.discard(outgoing)
    return found


def pair_switches(txs: list[BaseInvestmentTx]) -> SwitchPairing:
    legs = {
        id(tx): tx
        for tx in sorted(txs, key=lambda tx: tx.date.date())
        if isin_of(tx) and units_of(tx) > 0
    }
    incoming = [i for i, tx in legs.items() if tx.type in OUTGOING_LEG]
    outgoing = [i for i, tx in legs.items() if tx.type in OUTGOING_LEG.values()]
    pairs: list[SwitchPair] = []
    ambiguous: set[int] = set()
    used: set[int] = set()

    def is_interchangeable(incomings: set[int], outgoings: set[int]) -> bool:
        return (
            len(incomings) == len(outgoings)
            and len({isin_of(legs[i]) for i in incomings}) == 1
            and len({isin_of(legs[o]) for o in outgoings}) == 1
        )

    def run(rule: _Rule, same_entity: bool, exact: bool) -> None:
        edges = {}
        for i in incoming:
            if i in used:
                continue
            candidates = {
                o
                for o in outgoing
                if o not in used
                and (legs[i].entity.id == legs[o].entity.id) == same_entity
                and (same_entity or legs[i].type == TxType.TRANSFER_IN)
                and _could_pair(legs[i], legs[o])
                and rule(legs[i], legs[o])
            }
            if candidates:
                edges[i] = candidates
        for incomings, outgoings in _components(edges):
            used.update(incomings | outgoings)
            found = _only_pairing(incomings, outgoings, edges)
            if found is None and is_interchangeable(incomings, outgoings):
                # Repeated switches between the same two funds: the order of the
                # dates settles it, and any other gives the same total
                found = list(
                    zip(
                        [i for i in incoming if i in incomings],
                        [o for o in outgoing if o in outgoings],
                    )
                )
            if found is None:
                ambiguous.update(incomings | outgoings)
                continue
            pairs.extend(SwitchPair(legs[i], legs[o], exact) for i, o in found)

    for rule, exact in (
        (_same_security, True),
        (_same_amount, True),
        (_similar_amount, False),
    ):
        for same_entity in (True, False):
            run(rule, same_entity, exact)
    return SwitchPairing(pairs, ambiguous)
