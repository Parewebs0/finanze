"""What a careful reader would point out in the ledger."""

import calendar
from collections import defaultdict
from dataclasses import field
from datetime import date, timedelta
from enum import Enum
from statistics import median
from typing import Optional

from domain.settings import ExpenseAnalysisConfig, ExpenseSavingsPocket
from domain.spending.analysis import (
    MonthPoint,
    RecurringCharge,
    SpendingTotals,
    baseline_months,
    budget_status,
    consumption_of,
    counted,
    in_range,
    pct1,
    recurring_charges,
    summarize,
)
from domain.spending.categories import INVOICES, UNCATEGORIZED, CategoryGroup
from domain.spending.ledger import Ledger, Movement, round2
from pydantic.dataclasses import dataclass

PRICE_RISE = 0.05
SPIKE_RATIO = 1.5
SPIKE_MIN = 50
UNUSUAL_RATIO = 3
UNUSUAL_MIN = 100
DUPLICATE_MIN = 5
UNCATEGORIZED_ALERT_PCT = 15
UPCOMING_DAYS = 31
CONSENT_ALERT_DAYS = 14
# Several tickets of the same price in a day are normal here
_REPEATED_CATEGORIES = {"transport", "restaurants"}


class InsightKind(str, Enum):
    BUDGET_EXCEEDED = "budgetExceeded"
    BUDGET_PACE = "budgetPace"
    PRICE_RISE = "priceRise"
    NEW_RECURRING = "newRecurring"
    DUPLICATE = "duplicate"
    UNUSUAL = "unusual"
    CATEGORY_SPIKE = "categorySpike"
    OVERSPENDING = "overspending"
    UNCATEGORIZED = "uncategorized"
    PENDING_MATCHES = "pendingMatches"
    INVOICE_TAXES = "invoiceTaxes"
    CONSENT_EXPIRING = "consentExpiring"


class Severity(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    INFO = "info"


@dataclass
class Insight:
    kind: InsightKind
    severity: Severity
    # Data to word the insight; texts belong to whoever shows it
    subject: Optional[str] = None
    category: Optional[str] = None
    amount: Optional[float] = None
    reference: Optional[float] = None
    day: Optional[date] = None
    movement_ids: list[str] = field(default_factory=list)


@dataclass
class MonthForecast:
    month: str
    spent: float
    pending_recurring: float
    expected_variable: float
    expected_consumption: float
    expected_income: float
    expected_saved: float
    # Complete months the estimate rests on
    based_on_months: int


@dataclass
class PocketBalance:
    name: str
    balance: float
    # The bank does not share it: without a balance given by the user, this is
    # the least it can hold according to the known movements
    is_minimum: bool
    as_of: date


@dataclass
class SpendingInsights:
    currency: str
    today: date
    forecast: Optional[MonthForecast]
    upcoming: list[RecurringCharge]
    alerts: list[Insight]


@dataclass
class ConnectionStatus:
    entity: str
    consent_expires: Optional[date] = None
    days_left: Optional[int] = None
    last_update: Optional[date] = None


@dataclass
class FinancialOverview:
    currency: str
    date: date
    net_worth: float
    net_worth_breakdown: dict[str, float]
    cash: float
    savings_pockets: list[PocketBalance]
    this_month: SpendingTotals
    average_month: Optional[MonthPoint]
    forecast: Optional[MonthForecast]
    fixed_monthly_charges: float
    runway_months: Optional[float]
    emergency_fund_target: Optional[float]
    investable_cash: Optional[float]
    alerts: list[Insight]
    connections: list[ConnectionStatus]
    history_since: Optional[date] = None
    investment_notes: Optional[str] = None


def average_month(months: list[MonthPoint]) -> Optional[MonthPoint]:
    if not months:
        return None
    totals: dict[str, float] = defaultdict(float)
    for month in months:
        for category, value in month.by_category.items():
            totals[category] += value

    def mean(values: list[float]) -> float:
        return round2(sum(values) / len(months))

    return MonthPoint(
        month=f"{months[0].month}/{months[-1].month}",
        income=mean([m.income for m in months]),
        consumption=mean([m.consumption for m in months]),
        invested=mean([m.invested for m in months]),
        saved=mean([m.saved for m in months]),
        by_category={
            c: round2(v / len(months))
            for c, v in sorted(totals.items(), key=lambda i: i[1], reverse=True)
        },
    )


def forecast_month(
    movements: list[Movement],
    recurring: list[RecurringCharge],
    months: list[MonthPoint],
    today: date,
) -> Optional[MonthForecast]:
    if not months:
        return None
    start = today.replace(day=1)
    last_day = calendar.monthrange(today.year, today.month)[1]
    end = today.replace(day=last_day)
    current = in_range(movements, start, end)
    spent = consumption_of(current)
    pending = round2(
        sum(r.last_amount for r in recurring if today < r.next_date <= end)
    )
    mean = average_month(months)
    fixed = sum(r.last_amount for r in recurring)
    variable = max(0.0, mean.consumption - fixed) / 30 * (last_day - today.day)
    income = summarize(current, 1).income
    expected_income = round2(max(income, mean.income))
    expected = round2(spent + pending + variable)
    return MonthForecast(
        month=today.strftime("%Y-%m"),
        spent=spent,
        pending_recurring=pending,
        expected_variable=round2(variable),
        expected_consumption=expected,
        expected_income=expected_income,
        expected_saved=round2(expected_income - expected),
        based_on_months=len(months),
    )


def _budget_alerts(movements, config, today: date) -> list[Insight]:
    start = today.replace(day=1)
    last_day = calendar.monthrange(today.year, today.month)[1]
    result = []
    for budget in budget_status(
        in_range(movements, start, today), config.budgets, start, today
    ):
        if budget.remaining < 0:
            kind, severity = InsightKind.BUDGET_EXCEEDED, Severity.HIGH
        elif (
            today.day >= 7 and budget.spent / today.day * last_day > budget.budget * 1.1
        ):
            kind, severity = InsightKind.BUDGET_PACE, Severity.MEDIUM
        else:
            continue
        result.append(
            Insight(
                kind=kind,
                severity=severity,
                category=budget.category,
                amount=budget.spent,
                reference=budget.budget,
            )
        )
    return result


def _recurring_alerts(
    movements, recurring: list[RecurringCharge], today: date
) -> list[Insight]:
    result = []
    first = min((m.date for m in movements), default=today)
    for charge in recurring:
        others = [
            -m.net_amount
            for m in movements
            if m.party_key == charge.key
            and m.date < charge.last_date
            and m.net_amount < 0
        ]
        usual = median(others) if others else charge.last_amount
        if charge.last_amount > usual * (1 + PRICE_RISE) + 0.01:
            result.append(
                Insight(
                    kind=InsightKind.PRICE_RISE,
                    severity=Severity.MEDIUM,
                    subject=charge.name,
                    category=charge.category,
                    amount=charge.last_amount,
                    reference=round2(usual),
                    day=charge.last_date,
                )
            )
        starts = min(
            (m.date for m in movements if m.party_key == charge.key), default=today
        )
        # Only new when the history goes back far enough to know it
        if (today - starts).days <= 70 and (starts - first).days >= 45:
            result.append(
                Insight(
                    kind=InsightKind.NEW_RECURRING,
                    severity=Severity.INFO,
                    subject=charge.name,
                    category=charge.category,
                    amount=charge.last_amount,
                    day=starts,
                )
            )
    return result


def _movement_alerts(movements, today: date) -> list[Insight]:
    recent = [
        m
        for m in movements
        if m.group == CategoryGroup.EXPENSE
        and today - timedelta(days=30) <= m.date <= today
        and not m.parent_id
    ]
    result = []
    seen: dict[tuple, Movement] = {}
    for movement in sorted(recent, key=lambda m: m.date):
        if (
            movement.merchant
            and -movement.amount >= DUPLICATE_MIN
            and movement.category not in _REPEATED_CATEGORIES
        ):
            key = (movement.party_key, movement.amount)
            other = seen.get(key)
            if other and (movement.date - other.date).days <= 1:
                result.append(
                    Insight(
                        kind=InsightKind.DUPLICATE,
                        severity=Severity.MEDIUM,
                        subject=movement.party,
                        category=movement.category,
                        amount=-movement.amount,
                        day=movement.date,
                        movement_ids=[other.id, movement.id],
                    )
                )
            seen[key] = movement

        peers = [
            -m.net_amount
            for m in movements
            if m.category == movement.category
            and m.id != movement.id
            and m.category != UNCATEGORIZED
        ]
        if len(peers) >= 5 and -movement.net_amount >= max(
            UNUSUAL_MIN, median(peers) * UNUSUAL_RATIO
        ):
            result.append(
                Insight(
                    kind=InsightKind.UNUSUAL,
                    severity=Severity.INFO,
                    subject=movement.party,
                    category=movement.category,
                    amount=round2(-movement.net_amount),
                    reference=round2(median(peers)),
                    day=movement.date,
                    movement_ids=[movement.id],
                )
            )
    return result


def _month_alerts(movements, months: list[MonthPoint], today: date) -> list[Insight]:
    mean = average_month(months)
    if mean is None:
        return []
    current = in_range(movements, today.replace(day=1), today)
    totals: dict[str, float] = defaultdict(float)
    for movement in current:
        if movement.group == CategoryGroup.EXPENSE:
            totals[movement.category] -= movement.net_amount
    result = [
        Insight(
            kind=InsightKind.CATEGORY_SPIKE,
            severity=Severity.MEDIUM,
            category=category,
            amount=round2(total),
            reference=mean.by_category.get(category, 0.0),
        )
        for category, total in totals.items()
        if category != UNCATEGORIZED
        and total - mean.by_category.get(category, 0.0) >= SPIKE_MIN
        and total >= mean.by_category.get(category, 0.0) * SPIKE_RATIO
    ]
    if mean.income > 0 and mean.saved < 0:
        result.append(
            Insight(
                kind=InsightKind.OVERSPENDING,
                severity=Severity.HIGH,
                amount=mean.consumption,
                reference=mean.income,
            )
        )
    return result


def _data_alerts(ledger: Ledger, movements, today: date) -> list[Insight]:
    current = [
        m
        for m in in_range(movements, today - timedelta(days=90), today)
        if m.group == CategoryGroup.EXPENSE
    ]
    unknown = [m for m in current if m.category == UNCATEGORIZED]
    whole = consumption_of(current)
    result = []
    if whole > 0:
        share = pct1(consumption_of(unknown) / whole * 100)
        if share >= UNCATEGORIZED_ALERT_PCT:
            result.append(
                Insight(
                    kind=InsightKind.UNCATEGORIZED,
                    severity=Severity.MEDIUM,
                    amount=consumption_of(unknown),
                    reference=share,
                )
            )
    if ledger.suggestions:
        result.append(
            Insight(
                kind=InsightKind.PENDING_MATCHES,
                severity=Severity.INFO,
                amount=round2(sum(s.amount for s in ledger.suggestions)),
                reference=len(ledger.suggestions),
            )
        )
    invoices = [
        m
        for m in in_range(movements, today - timedelta(days=90), today)
        if m.category == INVOICES
    ]
    if invoices:
        result.append(
            Insight(
                kind=InsightKind.INVOICE_TAXES,
                severity=Severity.MEDIUM,
                amount=round2(sum(m.net_amount for m in invoices)),
                movement_ids=[m.id for m in invoices],
            )
        )
    return result


_ORDER = {Severity.HIGH: 0, Severity.MEDIUM: 1, Severity.INFO: 2}


def find_insights(
    ledger: Ledger, config: ExpenseAnalysisConfig, currency: str, today: date
) -> SpendingInsights:
    movements = counted(ledger)
    months = baseline_months(movements, today)
    recurring = recurring_charges(movements, today)
    alerts = [
        *_budget_alerts(movements, config, today),
        *_recurring_alerts(movements, recurring, today),
        *_movement_alerts(movements, today),
        *_month_alerts(movements, months, today),
        *_data_alerts(ledger, movements, today),
    ]
    return SpendingInsights(
        currency=currency,
        today=today,
        forecast=forecast_month(movements, recurring, months, today),
        upcoming=sorted(
            (
                r
                for r in recurring
                if today <= r.next_date <= today + timedelta(days=UPCOMING_DAYS)
            ),
            key=lambda r: r.next_date,
        ),
        alerts=sorted(alerts, key=lambda a: _ORDER[a.severity]),
    )


def pocket_balances(
    ledger: Ledger, anchors: list[ExpenseSavingsPocket], today: date
) -> list[PocketBalance]:
    flows: dict[str, list[Movement]] = defaultdict(list)
    for movement in ledger.movements:
        if movement.pocket and movement.date <= today:
            flows[movement.pocket].append(movement)
    known = {a.name.lower(): a for a in anchors}
    names = {name.lower(): name for name in flows} | {
        a.name.lower(): a.name for a in anchors
    }
    result = []
    for key, name in names.items():
        anchor = known.get(key)
        balance = anchor.balance if anchor else 0.0
        lowest = 0.0
        for movement in sorted(flows.get(name, []), key=lambda m: m.date):
            if anchor and movement.date <= anchor.date:
                continue
            balance -= movement.amount
            lowest = min(lowest, balance)
        # A pocket cannot be negative: it held at least what was missing
        if not anchor:
            balance -= lowest
        result.append(
            PocketBalance(
                name=name,
                balance=round2(max(0.0, balance)),
                is_minimum=anchor is None,
                as_of=anchor.date if anchor else today,
            )
        )
    return [p for p in result if p.balance > 0]


def consent_alerts(connections: list[ConnectionStatus]) -> list[Insight]:
    return [
        Insight(
            kind=InsightKind.CONSENT_EXPIRING,
            severity=Severity.HIGH if c.days_left <= 3 else Severity.MEDIUM,
            subject=c.entity,
            day=c.consent_expires,
            reference=c.days_left,
        )
        for c in connections
        if c.days_left is not None and c.days_left <= CONSENT_ALERT_DAYS
    ]


def build_overview(
    ledger: Ledger,
    config: ExpenseAnalysisConfig,
    currency: str,
    today: date,
    net_worth: float,
    breakdown: dict[str, float],
    account_cash: float,
    connections: list[ConnectionStatus],
) -> FinancialOverview:
    movements = counted(ledger)
    insights = find_insights(ledger, config, currency, today)
    pockets = pocket_balances(ledger, config.savingsPockets, today)
    hidden = round2(sum(p.balance for p in pockets))
    cash = round2(account_cash + hidden)
    mean = average_month(baseline_months(movements, today))
    spending = mean.consumption if mean and mean.consumption > 0 else None
    target = round2(spending * config.emergencyMonths) if spending else None
    recurring = recurring_charges(movements, today)
    return FinancialOverview(
        currency=currency,
        date=today,
        net_worth=round2(net_worth + hidden),
        net_worth_breakdown=breakdown,
        cash=cash,
        savings_pockets=pockets,
        this_month=summarize(
            in_range(movements, today.replace(day=1), today), today.day
        ),
        average_month=mean,
        forecast=insights.forecast,
        fixed_monthly_charges=round2(sum(r.last_amount for r in recurring)),
        runway_months=pct1(cash / spending) if spending else None,
        emergency_fund_target=target,
        investable_cash=round2(max(0.0, cash - target)) if target else None,
        alerts=[*consent_alerts(connections), *insights.alerts],
        connections=connections,
        history_since=min((m.date for m in ledger.movements), default=None),
        investment_notes=config.investmentNotes,
    )
