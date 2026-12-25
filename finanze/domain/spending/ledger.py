"""Turns raw account movements into the ledger every spending figure uses."""

import calendar
import math
from collections import defaultdict
from dataclasses import field, replace
from datetime import date, timedelta
from enum import Enum
from typing import Optional
from uuid import UUID

from domain.cashflow import Converter
from domain.settings import ExpenseAnalysisConfig
from domain.spending.categories import (
    ALL_CATEGORIES,
    CANCELLED,
    CASH_WITHDRAWAL,
    BIZUM_RECEIVED,
    FAMILY_FRIENDS,
    FEES,
    INFLOW_CATEGORIES,
    INTEREST,
    INVOICES,
    OTHER_INCOME,
    OUTFLOW_CATEGORIES,
    OWN_TRANSFER,
    REFUNDS,
    REIMBURSEMENT,
    SALARY,
    SAVINGS_INVESTMENT,
    UNCATEGORIZED,
    CategoryGroup,
    category_group,
)
from domain.spending.concept import (
    Concept,
    MovementKind,
    fold,
    merchant_key,
    read_concept,
)
from domain.spending.rules import (
    INVOICE_NOTE,
    LABEL_CATEGORIES,
    SALARY_NOTE,
    merchant_category,
    note_category,
)
from domain.transactions import ACCOUNT_INCOMING_TYPES, AccountTx, LabelOrigin, TxType
from pydantic.dataclasses import dataclass

EARLY_PAYROLL_DAYS = 5
SWEEP_AFTER_PAYROLL_DAYS = 3
MIN_PAYROLL_MONTHS = 3
SPLIT_SEPARATOR = "::"
SPLIT_REST_ID = "rest"


class CategorySource(str, Enum):
    USER = "user"
    MATCH = "match"
    MERCHANT = "merchant"
    RULE = "rule"
    LABEL = "label"
    TYPE = "type"
    NONE = "none"


class MatchKind(str, Enum):
    REIMBURSEMENT = "reimbursement"
    REFUND = "refund"
    REVERSAL = "reversal"


@dataclass
class MovementMatch:
    """Money received that pays back part of an expense."""

    inflow_id: str
    expense_id: str
    kind: MatchKind
    amount: float
    score: float
    reason: str
    confirmed: bool = False


@dataclass
class Movement:
    id: str
    date: date
    # Day it counts for: a paycheck booked at the end of a month belongs to the
    # next one, and a reimbursement counts in the month of its expense
    period_date: date
    amount: float
    # Amount after reimbursements and refunds, the one every total uses
    net_amount: float
    currency: str
    concept: str
    kind: MovementKind
    category: str
    source: CategorySource
    confidence: float
    entity_id: Optional[UUID] = None
    entity_name: Optional[str] = None
    merchant: Optional[str] = None
    person: Optional[str] = None
    note: Optional[str] = None
    pocket: Optional[str] = None
    # Expense or income of the user's own business
    business: bool = False
    matches: list[MovementMatch] = field(default_factory=list)
    excluded: bool = False
    parent_id: Optional[str] = None

    @property
    def group(self) -> CategoryGroup:
        return category_group(self.category)

    @property
    def party(self) -> Optional[str]:
        return self.merchant or self.person or self.pocket

    @property
    def party_key(self) -> str:
        return merchant_key(self.party or self.concept)


@dataclass
class Ledger:
    movements: list[Movement]
    # Probable reimbursements waiting for a decision
    suggestions: list[MovementMatch] = field(default_factory=list)
    internal_transfers: int = 0


def round2(value: float) -> float:
    return math.floor(value * 100 + 0.5) / 100 + 0.0


def is_inflow(tx: AccountTx) -> bool:
    return tx.type in ACCOUNT_INCOMING_TYPES or tx.type == TxType.TRANSFER_IN


def split_parent_id(movement_id: str) -> str:
    return movement_id.split(SPLIT_SEPARATOR, 1)[0]


def _full_text(tx: AccountTx) -> str:
    name = " ".join((tx.name or "").split())
    party = " ".join((tx.counterparty or "").split())
    if party and party.lower() not in name.lower():
        return f"{name} - {party}" if name else party
    return name


@dataclass
class _Knowledge:
    """What the whole history tells about the names in it."""

    own_names: set[str]
    payroll_payers: set[str]


def _same_person(key: str, names: set[str]) -> bool:
    words = set(key.split())
    return len(words) >= 2 and any(
        words <= set(name.split()) or set(name.split()) <= words for name in names
    )


def _learn(txs: list[AccountTx], concepts: dict[UUID, Concept]) -> _Knowledge:
    own_names = set()
    months: dict[str, set[str]] = defaultdict(set)
    payers = set()
    for tx in txs:
        concept = concepts[tx.id]
        key = merchant_key(concept.merchant or concept.person)
        if not key:
            continue
        if tx.transfer_pair and concept.person and len(key.split()) >= 2:
            own_names.add(key)
        if is_inflow(tx):
            if SALARY_NOTE.search(fold(concept.note)) or SALARY_NOTE.search(
                fold(tx.name)
            ):
                payers.add(key)
            if concept.kind == MovementKind.TRANSFER and concept.merchant:
                months[key].add(tx.date.strftime("%Y-%m"))
                if INVOICE_NOTE.search(fold(concept.note)):
                    # A client that is billed, not an employer
                    months[key].discard(tx.date.strftime("%Y-%m"))
    payers |= {key for key, seen in months.items() if len(seen) >= MIN_PAYROLL_MONTHS}
    return _Knowledge(own_names=own_names, payroll_payers=payers)


_Choice = tuple[str, CategorySource, float]


def _income_category(tx: AccountTx, concept: Concept, known: _Knowledge) -> _Choice:
    if tx.type == TxType.INTEREST:
        return INTEREST, CategorySource.TYPE, 1
    if concept.kind == MovementKind.REFUND:
        return REFUNDS, CategorySource.RULE, 0.9
    if concept.person and _same_person(merchant_key(concept.person), known.own_names):
        return OWN_TRANSFER, CategorySource.RULE, 0.9
    text = fold(f"{concept.note or ''} {tx.name or ''}")
    if INVOICE_NOTE.search(text):
        return INVOICES, CategorySource.RULE, 0.9
    if SALARY_NOTE.search(text):
        return SALARY, CategorySource.RULE, 0.95
    if concept.merchant and merchant_key(concept.merchant) in known.payroll_payers:
        return SALARY, CategorySource.RULE, 0.85
    if concept.person:
        return BIZUM_RECEIVED, CategorySource.RULE, 0.6
    return OTHER_INCOME, CategorySource.TYPE, 0.4


def _outflow_category(tx: AccountTx, concept: Concept, known: _Knowledge) -> _Choice:
    if tx.type == TxType.FEE:
        return FEES, CategorySource.TYPE, 1
    if tx.linked_tx:
        return SAVINGS_INVESTMENT, CategorySource.TYPE, 1
    if concept.kind == MovementKind.CASH:
        return CASH_WITHDRAWAL, CategorySource.RULE, 0.95
    if concept.person:
        if _same_person(merchant_key(concept.person), known.own_names):
            return OWN_TRANSFER, CategorySource.RULE, 0.9
        if category := note_category(concept.note):
            return category, CategorySource.RULE, 0.75
        return FAMILY_FRIENDS, CategorySource.RULE, 0.5
    if category := merchant_category(concept.merchant):
        return category, CategorySource.RULE, 0.9
    if category := note_category(concept.note):
        return category, CategorySource.RULE, 0.75
    return UNCATEGORIZED, CategorySource.NONE, 0


def _label_category(
    tx: AccountTx, labels: dict[UUID, str], inflow: bool
) -> Optional[_Choice]:
    allowed = INFLOW_CATEGORIES if inflow else OUTFLOW_CATEGORIES
    for label in tx.labels or []:
        category = LABEL_CATEGORIES.get(labels.get(label.label_id, ""))
        if category not in allowed:
            continue
        if label.origin == LabelOrigin.MANUAL:
            return category, CategorySource.LABEL, 1
        confidence = float(label.confidence) if label.confidence is not None else 80
        return category, CategorySource.LABEL, min(confidence, 100) / 100
    return None


def _choose_category(
    tx: AccountTx,
    concept: Concept,
    known: _Knowledge,
    overrides: dict[str, str],
    learned: dict[str, str],
    labels: dict[UUID, str],
) -> _Choice:
    inflow = is_inflow(tx)
    allowed = INFLOW_CATEGORIES if inflow else OUTFLOW_CATEGORIES
    override = overrides.get(str(tx.id))
    if override in allowed:
        return override, CategorySource.USER, 1
    if tx.transfer_pair:
        return OWN_TRANSFER, CategorySource.MATCH, 1
    if concept.pocket:
        return OWN_TRANSFER, CategorySource.RULE, 0.95
    label = _label_category(tx, labels, inflow)
    if label and label[2] == 1:
        return label
    rule = learned.get(merchant_key(concept.merchant or concept.person))
    if rule in allowed:
        return rule, CategorySource.MERCHANT, 0.95
    choice = (_income_category if inflow else _outflow_category)(tx, concept, known)
    if label and label[2] > choice[2]:
        return label
    return choice


def _is_business(
    tx_id: str, category: str, concept: Concept, config: ExpenseAnalysisConfig
) -> bool:
    if tx_id in config.businessMovements:
        return config.businessMovements[tx_id]
    if category == INVOICES:
        return True
    return (
        merchant_key(concept.merchant or concept.person) in config.businessMerchants
        and category_group(category) == CategoryGroup.EXPENSE
    )


def _is_month_end(day: date) -> bool:
    last_day = calendar.monthrange(day.year, day.month)[1]
    return day.day > last_day - EARLY_PAYROLL_DAYS


def next_month(day: date) -> date:
    return (day.replace(day=1) + timedelta(days=32)).replace(day=1)


def _shift_months(movements: list[Movement]) -> list[Movement]:
    """Count a month-end paycheck, and the savings moved right after it, in the
    month it pays for."""
    paydays = [m.date for m in movements if m.category == SALARY]

    def shift(movement: Movement) -> Movement:
        if not _is_month_end(movement.date):
            return movement
        follows_payroll = any(
            0 <= (movement.date - day).days <= SWEEP_AFTER_PAYROLL_DAYS
            and _is_month_end(day)
            for day in paydays
        )
        moves = movement.category == SALARY or (
            follows_payroll and movement.category in (SAVINGS_INVESTMENT, OWN_TRANSFER)
        )
        if not moves:
            return movement
        return replace(movement, period_date=next_month(movement.date))

    return [shift(m) for m in movements]


def _apply_matches(
    movements: list[Movement], matches: list[MovementMatch]
) -> list[Movement]:
    by_id = {m.id: m for m in movements}
    for match in matches:
        inflow, expense = by_id[match.inflow_id], by_id[match.expense_id]
        reversal = match.kind == MatchKind.REVERSAL
        by_id[inflow.id] = replace(
            inflow,
            category=CANCELLED if reversal else REIMBURSEMENT,
            source=CategorySource.USER if match.confirmed else CategorySource.MATCH,
            confidence=match.score,
            net_amount=round2(inflow.net_amount - match.amount),
            period_date=expense.period_date,
            matches=[*inflow.matches, match],
        )
        changes = {
            "net_amount": round2(expense.net_amount + match.amount),
            "matches": [*expense.matches, match],
        }
        if reversal:
            changes |= {
                "category": CANCELLED,
                "source": CategorySource.MATCH,
                "confidence": match.score,
            }
        by_id[expense.id] = replace(expense, **changes)
    return [by_id[m.id] for m in movements]


def _apply_splits(
    movements: list[Movement], config: ExpenseAnalysisConfig
) -> list[Movement]:
    splits = {split.parentId: split for split in config.splits}
    result = []
    for movement in movements:
        split = splits.get(movement.id)
        if split is None or movement.amount >= 0 or not split.parts:
            result.append(movement)
            continue
        total = abs(movement.amount)
        # Reimbursements are shared among the parts
        ratio = movement.net_amount / movement.amount
        used = 0.0

        def part(part_id: str, amount: float, category: str, note: Optional[str]):
            return replace(
                movement,
                id=f"{movement.id}{SPLIT_SEPARATOR}{part_id}",
                amount=-round2(amount),
                net_amount=-round2(amount * ratio),
                category=category,
                source=CategorySource.USER,
                confidence=1,
                note=note or movement.note,
                parent_id=movement.id,
            )

        for item in split.parts:
            amount = min(abs(item.amount), max(0.0, total - used))
            if amount > 0 and item.category in OUTFLOW_CATEGORIES:
                used = round2(used + amount)
                result.append(part(item.id, amount, item.category, item.note))
        rest = round2(total - used)
        if rest > 0.009:
            result.append(part(SPLIT_REST_ID, rest, movement.category, None))
    return result


def build_ledger(
    txs: list[AccountTx],
    config: ExpenseAnalysisConfig,
    convert: Converter,
    currency: str,
    labels: Optional[dict[UUID, str]] = None,
) -> Ledger:
    """``txs`` should be the whole history: names of the user, employers and
    clients are learned from it."""
    from domain.spending.matching import find_matches

    txs = [tx for tx in txs if tx.id is not None]
    ids = {tx.id for tx in txs}
    concepts = {tx.id: read_concept(tx.name, tx.counterparty) for tx in txs}
    known = _learn(txs, concepts)
    overrides = {o.txId: o.category for o in config.overrides}
    learned = {
        r.merchant: r.category
        for r in config.merchantRules
        if r.category in ALL_CATEGORIES
    }

    movements = []
    internal = 0
    for tx in txs:
        if tx.transfer_pair and tx.transfer_pair.tx_id in ids:
            internal += 1
        converted = convert(abs(tx.amount), tx.currency)
        if converted is None:
            continue
        amount = round2(float(converted) * (1 if is_inflow(tx) else -1))
        concept = concepts[tx.id]
        category, source, confidence = _choose_category(
            tx, concept, known, overrides, learned, labels or {}
        )
        day = tx.date.date()
        movements.append(
            Movement(
                id=str(tx.id),
                date=day,
                period_date=day,
                amount=amount,
                net_amount=amount,
                currency=currency,
                concept=_full_text(tx),
                kind=concept.kind,
                category=category,
                source=source,
                confidence=round(confidence, 2),
                entity_id=tx.entity.id,
                entity_name=tx.entity.name,
                merchant=concept.merchant,
                person=concept.person,
                note=concept.note,
                pocket=concept.pocket,
                business=_is_business(str(tx.id), category, concept, config),
            )
        )
    movements.sort(key=lambda m: (m.date, m.id), reverse=True)
    movements = _shift_months(movements)
    applied, suggestions = find_matches(movements, config)
    movements = _apply_splits(_apply_matches(movements, applied), config)

    excluded = set(config.excluded)
    return Ledger(
        movements=[
            replace(m, excluded=m.id in excluded or (m.parent_id or "") in excluded)
            for m in movements
        ],
        suggestions=suggestions,
        internal_transfers=internal,
    )
