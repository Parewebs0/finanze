"""Spending analysis engine.

Server-side counterpart of ``frontend/app/src/utils/expenseAnalysis``, so MCP
clients get the same figures as the analysis page. Both sides are checked
against ``tests/resources/expense_analysis_parity.json``: change them together.
"""

import calendar
import math
import re
import unicodedata
from dataclasses import field, replace
from datetime import date, timedelta
from enum import Enum
from typing import Optional
from uuid import UUID, uuid4

from domain.cashflow import Converter
from domain.settings import (
    ExpenseAnalysisConfig,
    ExpenseBudget,
    ExpenseCategoryOverride,
    ExpenseSplitPart,
    ExpenseTxSplit,
)
from domain.transactions import AccountTx, TxType
from pydantic.dataclasses import dataclass

EARLY_PAYROLL_DAYS = 5
SWEEP_AFTER_PAYROLL_DAYS = 3
RECURRING_MONTHS = 6
RECURRING_MAX_DEVIATION = 0.15
EVOLUTION_MONTHS = 12
TOP_MERCHANTS = 15
# A booking counts for a later day by at most this many days
MONTH_SHIFT_MAX_DAYS = EARLY_PAYROLL_DAYS + SWEEP_AFTER_PAYROLL_DAYS
SPLIT_SEPARATOR = "::"
SPLIT_REST_ID = "rest"

INFLOW_TYPES = {
    TxType.INFLOW,
    TxType.TRANSFER_IN,
    TxType.INTEREST,
    TxType.DIVIDEND,
    TxType.SELL,
    TxType.REPAYMENT,
    TxType.RIGHT_SELL,
    TxType.SWITCH_TO,
    TxType.SWAP_TO,
}

SALARY_HINT = re.compile(
    r"n[oó]mina|abono\s*nomina|payroll|salary|salario|paga\s*extra|finiquito",
    re.IGNORECASE,
)
SAVINGS_DESTINATION_HINT = re.compile(
    r"myinvestor|my investor|indexa|degiro|trade\s*republic|broker|ahorro|fondo|inversi[oó]n",
    re.IGNORECASE,
)
TRANSFER_HINT = re.compile(
    r"transfer|traspaso|abono en cuenta|orden de pago|myinvestor|indexa|degiro|broker|fondo",
    re.IGNORECASE,
)


class CategoryGroup(str, Enum):
    INCOME = "income"
    EXPENSE = "expense"


class RuleBucketName(str, Enum):
    NEEDS = "needs"
    WANTS = "wants"
    SAVINGS = "savings"


RULE_TARGETS = {
    RuleBucketName.NEEDS: 50,
    RuleBucketName.WANTS: 30,
    RuleBucketName.SAVINGS: 20,
}

UNCATEGORIZED = "uncategorized"
OWN_TRANSFER = "ownTransfer"
SAVINGS_INVESTMENT = "savingsInvestment"
CASH_WITHDRAWAL = "cashWithdrawal"

INCOME_CATEGORIES = ("salary", "otherIncome", "bizumReceived", "interest")
EXPENSE_CATEGORIES = (
    "housing",
    "utilities",
    "groceries",
    "restaurants",
    "transport",
    "subscriptions",
    "leisure",
    "health",
    "shopping",
    "familyFriends",
    "sports",
    "travel",
    "beauty",
    "softwareAi",
    "education",
    "pets",
    "insurance",
    "fees",
    CASH_WITHDRAWAL,
    UNCATEGORIZED,
    OWN_TRANSFER,
    SAVINGS_INVESTMENT,
)
NEEDS_CATEGORIES = frozenset(
    {"housing", "utilities", "groceries", "transport", "health", "insurance"}
)
# Outflows that move the user's own money instead of consuming it
NON_CONSUMPTION_CATEGORIES = frozenset({OWN_TRANSFER, SAVINGS_INVESTMENT})


def category_group(category: str) -> CategoryGroup:
    if category in INCOME_CATEGORIES:
        return CategoryGroup.INCOME
    return CategoryGroup.EXPENSE


def rule_bucket(category: str) -> RuleBucketName:
    if category == SAVINGS_INVESTMENT:
        return RuleBucketName.SAVINGS
    if category in NEEDS_CATEGORIES:
        return RuleBucketName.NEEDS
    return RuleBucketName.WANTS


@dataclass
class ExpenseMovement:
    id: str
    date: date
    # Day the movement counts for: a paycheck booked at the end of a month
    # belongs to the next one
    period_date: date
    amount: float
    currency: str
    concept: str
    category: str
    entity_id: Optional[UUID] = None
    entity_name: Optional[str] = None
    excluded: bool = False
    parent_id: Optional[str] = None


@dataclass
class CategoryTotal:
    category: str
    total: float
    count: int
    pct_of_expenses: Optional[float] = None
    previous_total: Optional[float] = None


@dataclass
class ExpenseTotals:
    income: float
    # Every outflow, own transfers and investments included
    expenses: float
    # Outflows without own transfers and investments
    consumption: float
    own_transfers: float
    invested: float
    net: float
    avg_daily_expenses: float
    # Invested / income, as shown in the app
    invested_rate_pct: float
    # (income - consumption) / income
    kept_rate_pct: float


@dataclass
class RuleBucket:
    value: float
    pct_of_income: float
    target_pct: int


@dataclass
class ExpenseBudgetStatus:
    category: str
    monthly_budget: float
    budget: float
    spent: float
    remaining: float
    pct_used: float


@dataclass
class RecurringExpense:
    concept: str
    category: str
    avg_amount: float
    months_seen: int
    times: int


@dataclass
class MerchantTotal:
    concept: str
    total: float
    count: int


@dataclass
class MonthPoint:
    month: str
    income: float
    expenses: float


@dataclass
class ExpensePlan:
    incomes: list[ExpenseBudget]
    expenses: list[ExpenseBudget]
    expected_savings: float


@dataclass
class ExpenseAnalysisQuery:
    currency: str
    from_date: date
    to_date: date
    entities: Optional[list[UUID]] = None


@dataclass
class ExpenseMovementsQuery(ExpenseAnalysisQuery):
    categories: Optional[list[str]] = None
    search: Optional[str] = None
    include_excluded: bool = False


@dataclass
class ExpenseAnalysis:
    currency: str
    from_date: date
    to_date: date
    entities: list[str]
    totals: ExpenseTotals
    previous: ExpenseTotals
    by_category: list[CategoryTotal]
    rule_50_30_20: dict[str, RuleBucket]
    budgets: list[ExpenseBudgetStatus]
    recurring: list[RecurringExpense]
    recurring_monthly_total: float
    top_merchants: list[MerchantTotal]
    evolution: list[MonthPoint]
    uncategorized_count: int
    uncategorized_total: float
    excluded_count: int
    # Both legs of transfers between the analyzed accounts, left out of totals
    internal_transfers_count: int = 0
    first_movement: Optional[date] = None
    last_movement: Optional[date] = None
    plan: Optional[ExpensePlan] = None


def round2(value: float) -> float:
    # Same rounding as Math.round, so figures match the frontend
    return math.floor(value * 100 + 0.5) / 100 + 0.0


def _pct1(value: float) -> float:
    return math.floor(value * 10 + 0.5) / 10 + 0.0


def is_inflow(tx: AccountTx) -> bool:
    return tx.type in INFLOW_TYPES


def _categorize(tx: AccountTx, amount: float, overrides: dict[str, str]) -> str:
    if amount > 0 or is_inflow(tx):
        return "interest" if tx.type == TxType.INTEREST else "otherIncome"
    override = overrides.get(str(tx.id))
    if override and category_group(override) != CategoryGroup.INCOME:
        return override
    if tx.type == TxType.FEE:
        return "fees"
    if tx.linked_tx:
        return SAVINGS_INVESTMENT
    if tx.transfer_pair:
        return OWN_TRANSFER
    return UNCATEGORIZED


def concept_of(tx: AccountTx) -> str:
    name = (tx.name or "").strip()
    counterparty = (tx.counterparty or "").strip()
    if counterparty and counterparty.lower() not in name.lower():
        return f"{name} - {counterparty}" if name else counterparty
    return name


def build_movements(
    txs: list[AccountTx],
    config: ExpenseAnalysisConfig,
    convert: Converter,
    currency: str,
) -> list[ExpenseMovement]:
    known = set(INCOME_CATEGORIES) | set(EXPENSE_CATEGORIES)
    overrides = {o.txId: o.category for o in config.overrides if o.category in known}
    movements = []
    for tx in txs:
        converted = convert(abs(tx.amount), tx.currency)
        if converted is None:
            continue
        amount = float(converted)
        amount = round2(amount if is_inflow(tx) else -amount)
        movements.append(
            ExpenseMovement(
                id=str(tx.id),
                date=tx.date.date(),
                period_date=tx.date.date(),
                amount=amount,
                currency=currency,
                concept=concept_of(tx),
                category=_categorize(tx, amount, overrides),
                entity_id=tx.entity.id,
                entity_name=tx.entity.name,
            )
        )
    movements = apply_month_shifts(movements)
    movements.sort(key=lambda m: m.date, reverse=True)
    excluded = set(config.excluded)
    return [
        replace(m, excluded=m.id in excluded or (m.parent_id or "") in excluded)
        for m in _apply_splits(movements, config)
    ]


def _apply_splits(
    movements: list[ExpenseMovement], config: ExpenseAnalysisConfig
) -> list[ExpenseMovement]:
    splits = {split.parentId: split for split in config.splits}
    result = []
    for movement in movements:
        split = splits.get(movement.id)
        if split is None or movement.amount >= 0 or not split.parts:
            result.append(movement)
            continue
        total = abs(movement.amount)
        used = 0.0
        for part in split.parts:
            amount = min(abs(part.amount), max(0.0, total - used))
            if amount <= 0:
                continue
            used = round2(used + amount)
            result.append(
                replace(
                    movement,
                    id=f"{movement.id}{SPLIT_SEPARATOR}{part.id}",
                    amount=-round2(amount),
                    category=part.category,
                    concept=f"{movement.concept} · {part.note}"
                    if part.note
                    else movement.concept,
                    parent_id=movement.id,
                )
            )
        rest = round2(total - used)
        if rest > 0.009:
            result.append(
                replace(
                    movement,
                    id=f"{movement.id}{SPLIT_SEPARATOR}{SPLIT_REST_ID}",
                    amount=-rest,
                    category=CASH_WITHDRAWAL,
                    parent_id=movement.id,
                )
            )
    return result


def _is_salary(movement: ExpenseMovement) -> bool:
    return movement.category == "salary" or bool(SALARY_HINT.search(movement.concept))


def _is_month_end(day: date) -> bool:
    last_day = calendar.monthrange(day.year, day.month)[1]
    return day.day > last_day - EARLY_PAYROLL_DAYS


def _next_month(day: date) -> date:
    return (day.replace(day=1) + timedelta(days=32)).replace(day=1)


def apply_month_shifts(movements: list[ExpenseMovement]) -> list[ExpenseMovement]:
    """Count a month-end paycheck, and the savings sweep right after it, in the
    month it pays for."""
    dated = [
        replace(m, period_date=_next_month(m.date))
        if _is_salary(m) and _is_month_end(m.date)
        else m
        for m in movements
    ]
    payrolls = [m for m in dated if _is_salary(m)]

    def shift(movement: ExpenseMovement) -> ExpenseMovement:
        text = f"{movement.concept} {movement.entity_name or ''}"
        if movement.amount >= 0 or not (
            movement.category in NON_CONSUMPTION_CATEGORIES
            or TRANSFER_HINT.search(text)
        ):
            return movement
        payroll = next(
            (
                p
                for p in payrolls
                if 0 <= (movement.date - p.date).days <= SWEEP_AFTER_PAYROLL_DAYS
            ),
            None,
        )
        if payroll is None:
            is_sweep = (
                movement.category == SAVINGS_INVESTMENT
                or SAVINGS_DESTINATION_HINT.search(text)
            )
            if is_sweep and _is_month_end(movement.date):
                return replace(movement, period_date=_next_month(movement.date))
            return movement
        if not _is_month_end(payroll.date) and not _is_month_end(movement.date):
            return movement
        return replace(movement, period_date=payroll.period_date)

    return [shift(m) for m in dated]


def in_range(
    movements: list[ExpenseMovement], from_date: date, to_date: date
) -> list[ExpenseMovement]:
    return [m for m in movements if from_date <= m.period_date <= to_date]


def totals_by_category(movements: list[ExpenseMovement]) -> list[CategoryTotal]:
    totals: dict[str, list] = {}
    for movement in movements:
        entry = totals.setdefault(movement.category, [0.0, 0])
        entry[0] += movement.amount
        entry[1] += 1
    return sorted(
        (
            CategoryTotal(category=category, total=round2(total), count=count)
            for category, (total, count) in totals.items()
        ),
        key=lambda c: abs(c.total),
        reverse=True,
    )


def summarize(categories: list[CategoryTotal], days: int) -> ExpenseTotals:
    def outflow(*names: str) -> float:
        return round2(-sum(c.total for c in categories if c.category in names))

    income = round2(
        sum(
            c.total
            for c in categories
            if category_group(c.category) == CategoryGroup.INCOME
        )
    )
    expenses = outflow(*EXPENSE_CATEGORIES)
    own_transfers = outflow(OWN_TRANSFER)
    invested = outflow(SAVINGS_INVESTMENT)
    consumption = round2(expenses - own_transfers - invested)
    return ExpenseTotals(
        income=income,
        expenses=expenses,
        consumption=consumption,
        own_transfers=own_transfers,
        invested=invested,
        net=round2(income - expenses),
        avg_daily_expenses=round2(expenses / max(1, days)),
        invested_rate_pct=_pct1(invested / income * 100) if income > 0 else 0.0,
        kept_rate_pct=_pct1((income - consumption) / income * 100)
        if income > 0
        else 0.0,
    )


def rule_50_30_20(
    categories: list[CategoryTotal], income: float
) -> dict[str, RuleBucket]:
    values = {bucket: 0.0 for bucket in RuleBucketName}
    for category in categories:
        if category_group(category.category) == CategoryGroup.EXPENSE:
            values[rule_bucket(category.category)] += -category.total
    base = income if income > 0 else (sum(values.values()) or 1)
    return {
        bucket.value: RuleBucket(
            value=round2(value),
            pct_of_income=_pct1(100 * value / base),
            target_pct=RULE_TARGETS[bucket],
        )
        for bucket, value in values.items()
    }


def budget_status(
    movements: list[ExpenseMovement],
    budgets: list[ExpenseBudget],
    from_date: date,
    to_date: date,
) -> list[ExpenseBudgetStatus]:
    months = max(
        1,
        (to_date.year - from_date.year) * 12 + to_date.month - from_date.month + 1,
    )
    result = []
    for item in budgets:
        spent = round2(
            sum(
                -m.amount
                for m in movements
                if m.amount < 0 and m.category == item.category
            )
        )
        budget = item.amount * months
        result.append(
            ExpenseBudgetStatus(
                category=item.category,
                monthly_budget=item.amount,
                budget=round2(budget),
                spent=spent,
                remaining=round2(budget - spent),
                pct_used=_pct1(spent / budget * 100) if budget > 0 else 0.0,
            )
        )
    return sorted(result, key=lambda b: b.budget, reverse=True)


def normalize_concept(concept: str) -> str:
    text = unicodedata.normalize("NFD", concept.lower())
    text = re.sub(r"[\u0300-\u036f]", "", text)
    text = re.sub(
        r"\d{4,}|\d{2}/\d{2}/\d{2,4}|tarj[^,]*|comision[^,]*|[0-9]+", "", text
    )
    text = re.sub(r"[^a-z ]", " ", text)
    return " ".join(text.split())[:60]


def _months_before(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 - months
    year, month = divmod(index, 12)
    # Date.setMonth overflows into the next month instead of clamping
    return date(year, month + 1, 1) + timedelta(days=day.day - 1)


def detect_recurring_expenses(
    movements: list[ExpenseMovement], today: date, months: int = RECURRING_MONTHS
) -> list[RecurringExpense]:
    since = _months_before(today, months)
    groups: dict[str, list[ExpenseMovement]] = {}
    for movement in movements:
        if movement.amount >= 0 or movement.period_date < since:
            continue
        key = normalize_concept(movement.concept)
        if len(key) >= 4:
            groups.setdefault(key, []).append(movement)

    result = []
    for group in groups.values():
        months_seen = len({m.period_date.strftime("%Y-%m") for m in group})
        if months_seen < 2:
            continue
        amounts = [-m.amount for m in group]
        average = sum(amounts) / len(amounts)
        if max(abs(a - average) / average for a in amounts) > RECURRING_MAX_DEVIATION:
            continue
        latest = max(m.period_date for m in group)
        example = [m for m in group if m.period_date == latest][-1]
        result.append(
            RecurringExpense(
                concept=example.concept,
                category=example.category,
                avg_amount=round2(average),
                months_seen=months_seen,
                times=len(group),
            )
        )
    return sorted(result, key=lambda r: r.avg_amount, reverse=True)


def top_merchants(
    movements: list[ExpenseMovement], limit: int = TOP_MERCHANTS
) -> list[MerchantTotal]:
    totals: dict[str, list] = {}
    for movement in movements:
        if movement.amount >= 0:
            continue
        entry = totals.setdefault(movement.concept, [0.0, 0])
        entry[0] += -movement.amount
        entry[1] += 1
    merchants = [
        MerchantTotal(concept=concept, total=round2(total), count=count)
        for concept, (total, count) in totals.items()
    ]
    return sorted(merchants, key=lambda m: m.total, reverse=True)[:limit]


def monthly_evolution(
    movements: list[ExpenseMovement], today: date, months: int = EVOLUTION_MONTHS
) -> list[MonthPoint]:
    first = today.replace(day=1)
    keys = [
        _months_before(first, offset).strftime("%Y-%m")
        for offset in range(months - 1, -1, -1)
    ]
    points = {key: [0.0, 0.0] for key in keys}
    for movement in movements:
        point = points.get(movement.period_date.strftime("%Y-%m"))
        if point is None:
            continue
        if category_group(movement.category) == CategoryGroup.INCOME:
            point[0] += movement.amount
        else:
            point[1] += -movement.amount
    return [
        MonthPoint(month=key, income=round2(income), expenses=round2(expenses))
        for key, (income, expenses) in points.items()
    ]


def drop_internal_transfers(txs: list[AccountTx]) -> tuple[list[AccountTx], int]:
    """Drop transfers whose two legs are both in ``txs``, otherwise moving money
    between the analyzed accounts would count as income and as an expense."""
    ids = {tx.id for tx in txs}
    kept = [
        tx
        for tx in txs
        if not (tx.transfer_pair is not None and tx.transfer_pair.tx_id in ids)
    ]
    return kept, len(txs) - len(kept)


def analysis_window(from_date: date, to_date: date, today: date) -> tuple[date, date]:
    """Range of booked movements every block of the analysis needs."""
    length = (to_date - from_date).days + 1
    starts = [
        from_date - timedelta(days=length),
        _months_before(today, RECURRING_MONTHS),
        _months_before(today.replace(day=1), EVOLUTION_MONTHS - 1),
    ]
    return min(starts) - timedelta(days=MONTH_SHIFT_MAX_DAYS), max(to_date, today)


def analyze(
    movements: list[ExpenseMovement],
    config: ExpenseAnalysisConfig,
    query: ExpenseAnalysisQuery,
    today: date,
    internal_transfers: int = 0,
) -> ExpenseAnalysis:
    days = (query.to_date - query.from_date).days + 1
    counted = [m for m in movements if not m.excluded]
    current = in_range(counted, query.from_date, query.to_date)
    previous = in_range(
        counted,
        query.from_date - timedelta(days=days),
        query.from_date - timedelta(days=1),
    )

    categories = totals_by_category(current)
    previous_categories = totals_by_category(previous)
    totals = summarize(categories, days)
    previous_totals = {c.category: c.total for c in previous_categories}
    for category in categories:
        category.previous_total = previous_totals.get(category.category, 0.0)
        if category_group(category.category) == CategoryGroup.EXPENSE:
            category.pct_of_expenses = _pct1(
                -category.total / (totals.expenses or 1) * 100
            )

    recurring = detect_recurring_expenses(counted, today)
    uncategorized = [m for m in current if m.category == UNCATEGORIZED]
    plan = None
    if config.planBudgets or config.planIncomes:
        plan = ExpensePlan(
            incomes=config.planIncomes,
            expenses=config.planBudgets,
            expected_savings=round2(
                sum(i.amount for i in config.planIncomes)
                - sum(b.amount for b in config.planBudgets)
            ),
        )

    return ExpenseAnalysis(
        currency=query.currency,
        from_date=query.from_date,
        to_date=query.to_date,
        entities=sorted({m.entity_name for m in movements if m.entity_name}),
        totals=totals,
        previous=summarize(previous_categories, days),
        by_category=categories,
        rule_50_30_20=rule_50_30_20(categories, totals.income),
        budgets=budget_status(current, config.budgets, query.from_date, query.to_date),
        recurring=recurring,
        recurring_monthly_total=round2(sum(r.avg_amount for r in recurring)),
        top_merchants=top_merchants(current),
        evolution=monthly_evolution(counted, today),
        uncategorized_count=len(uncategorized),
        uncategorized_total=round2(-sum(m.amount for m in uncategorized)),
        excluded_count=sum(
            1 for m in in_range(movements, query.from_date, query.to_date) if m.excluded
        ),
        internal_transfers_count=internal_transfers,
        first_movement=min((m.date for m in movements), default=None),
        last_movement=max((m.date for m in movements), default=None),
        plan=plan,
    )


@dataclass
class CategorizeMovement:
    movement_id: str
    category: str


@dataclass
class SplitMovementPart:
    category: str
    amount: float
    note: Optional[str] = None


@dataclass
class ExpenseConfigChange:
    """Partial change to the analysis configuration; unset fields are kept."""

    categorize: list[CategorizeMovement] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    include: list[str] = field(default_factory=list)
    split_id: Optional[str] = None
    split_parts: list[SplitMovementPart] = field(default_factory=list)
    budget: Optional[ExpenseBudget] = None
    budget_plan: bool = False
    remove_budget: Optional[str] = None
    context: Optional[str] = None


def _require_expense_category(category: str) -> None:
    if category not in EXPENSE_CATEGORIES:
        raise ValueError(
            f"Unknown expense category '{category}'. Use one of: "
            f"{', '.join(EXPENSE_CATEGORIES)}"
        )


def _without(budgets: list[ExpenseBudget], category: str) -> list[ExpenseBudget]:
    return [b for b in budgets if b.category != category]


def apply_change(
    config: ExpenseAnalysisConfig, change: ExpenseConfigChange
) -> ExpenseAnalysisConfig:
    overrides = config.overrides
    if change.categorize:
        for item in change.categorize:
            _require_expense_category(item.category)
            if SPLIT_SEPARATOR in item.movement_id:
                raise ValueError(
                    "Parts of a split movement are changed by splitting it again"
                )
        assigned = {c.movement_id: c.category for c in change.categorize}
        overrides = [o for o in overrides if o.txId not in assigned] + [
            ExpenseCategoryOverride(txId=tx_id, category=category)
            for tx_id, category in assigned.items()
        ]

    excluded = [
        tx_id
        for tx_id in dict.fromkeys([*config.excluded, *change.exclude])
        if tx_id not in change.include
    ]

    splits = config.splits
    if change.split_id:
        for part in change.split_parts:
            _require_expense_category(part.category)
            if part.amount <= 0:
                raise ValueError("Split amounts must be positive")
        splits = [s for s in splits if s.parentId != change.split_id]
        if change.split_parts:
            splits = splits + [
                ExpenseTxSplit(
                    parentId=change.split_id,
                    parts=[
                        ExpenseSplitPart(
                            id=uuid4().hex[:8],
                            category=part.category,
                            amount=round2(part.amount),
                            note=part.note,
                        )
                        for part in change.split_parts
                    ],
                )
            ]

    budgets, plan_budgets = config.budgets, config.planBudgets
    if change.remove_budget:
        if change.budget_plan:
            plan_budgets = _without(plan_budgets, change.remove_budget)
        else:
            budgets = _without(budgets, change.remove_budget)
    if change.budget:
        _require_expense_category(change.budget.category)
        if change.budget.amount <= 0:
            raise ValueError("Budget amount must be positive")
        if change.budget_plan:
            plan_budgets = _without(plan_budgets, change.budget.category) + [
                change.budget
            ]
        else:
            budgets = _without(budgets, change.budget.category) + [change.budget]

    return replace(
        config,
        overrides=overrides,
        excluded=excluded,
        splits=splits,
        budgets=budgets,
        planBudgets=plan_budgets,
        context=config.context if change.context is None else change.context,
    )
