import calendar
import math
from collections import defaultdict
from dataclasses import field
from datetime import date, timedelta
from statistics import median
from typing import Optional
from uuid import UUID

from domain.settings import ExpenseAnalysisConfig, ExpenseBudget
from domain.spending.categories import (
    BIZUM_RECEIVED,
    FAMILY_FRIENDS,
    INVOICES,
    OTHER_INCOME,
    UNCATEGORIZED,
    CategoryGroup,
    RuleBucketName,
    rule_bucket,
)
from domain.spending.rules import is_fine
from domain.spending.ledger import (
    CategorySource,
    Ledger,
    Movement,
    MovementMatch,
    round2,
)
from pydantic.dataclasses import dataclass

RECURRING_MONTHS = 6
RECURRING_MAX_DEVIATION = 0.15
EVOLUTION_MONTHS = 12
TOP_MERCHANTS = 15
BASELINE_MONTHS = 3
REVIEW_CONFIDENCE = 0.6
COVERAGE_DAYS = 90
MAIN_BANK_SHARE = 0.1
# A quiet first days of the history do not make a period incomplete
COVERAGE_MARGIN_DAYS = 3
REVIEW_PERSON_AMOUNT = 100
_DECIDED = (CategorySource.USER, CategorySource.ASSISTANT)
RULE_TARGETS = {
    RuleBucketName.NEEDS: 50,
    RuleBucketName.WANTS: 30,
    RuleBucketName.SAVINGS: 20,
}


@dataclass
class SpendingQuery:
    currency: str
    from_date: date
    to_date: date
    entities: Optional[list[UUID]] = None
    category: Optional[str] = None
    # True: only the user's business. False: only personal. None: both
    business: Optional[bool] = None


@dataclass
class SpendingTotals:
    income: float
    # Net expenses: without transfers, investments or what was paid back
    consumption: float
    invested: float
    # income - consumption, invested money included
    saved: float
    savings_rate_pct: Optional[float]
    avg_daily_consumption: float
    # Money friends or shops gave back, already taken out of consumption
    reimbursed: float


@dataclass
class CategoryTotal:
    category: str
    total: float
    count: int
    pct: float
    previous_total: float
    change_pct: Optional[float] = None


@dataclass
class RuleBucket:
    value: float
    pct_of_income: float
    target_pct: int


@dataclass
class BudgetStatus:
    category: str
    monthly_budget: float
    budget: float
    spent: float
    remaining: float
    pct_used: float


@dataclass
class RecurringCharge:
    name: str
    key: str
    category: str
    avg_amount: float
    last_amount: float
    months_seen: int
    last_date: date
    next_date: date


@dataclass
class MerchantTotal:
    name: str
    category: str
    total: float
    count: int


@dataclass
class DayPoint:
    date: date
    income: float
    expenses: float


@dataclass
class MonthPoint:
    month: str
    income: float
    consumption: float
    invested: float
    saved: float
    by_category: dict[str, float] = field(default_factory=dict)


@dataclass
class DataQuality:
    first_movement: Optional[date]
    # Before this day some of the main banks have no data
    complete_since: Optional[date]
    last_movement: Optional[date]
    uncategorized_count: int
    uncategorized_pct: float
    pending_suggestions: int
    excluded_count: int


@dataclass
class SpendingAnalysis:
    currency: str
    from_date: date
    to_date: date
    entities: list[str]
    totals: SpendingTotals
    # None when some main bank has no data for those days
    previous: Optional[SpendingTotals]
    by_category: list[CategoryTotal]
    income_by_category: list[CategoryTotal]
    rule_50_30_20: dict[str, RuleBucket]
    budgets: list[BudgetStatus]
    recurring: list[RecurringCharge]
    recurring_monthly_total: float
    top_merchants: list[MerchantTotal]
    evolution: list[MonthPoint]
    data_quality: DataQuality
    daily: list[DayPoint] = field(default_factory=list)
    year_heatmap: dict[str, float] = field(default_factory=dict)


@dataclass
class ReviewMerchant:
    name: str
    key: str
    count: int
    total: float
    suggested_category: Optional[str]
    last_date: date
    movement_ids: list[str]


@dataclass
class ReviewSuggestion:
    match: MovementMatch
    inflow: Movement
    expense: Movement


@dataclass
class SpendingReview:
    merchants: list[ReviewMerchant]
    suggestions: list[ReviewSuggestion]
    unmatched_received: list[Movement]
    unclear: list[Movement]


@dataclass
class BusinessSummary:
    currency: str
    from_date: date
    to_date: date
    invoiced_received: float
    expenses: float
    by_category: dict[str, float]
    movements: list[Movement]
    # Not marked, but typical of a freelancer. The user has to decide
    candidates: list[Movement]


def pct1(value: float) -> float:
    return math.floor(value * 10 + 0.5) / 10 + 0.0


def add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month = index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def counted(ledger: Ledger, business: Optional[bool] = None) -> list[Movement]:
    return [
        m
        for m in ledger.movements
        if not m.excluded and (business is None or m.business == business)
    ]


def in_range(movements: list[Movement], start: date, end: date) -> list[Movement]:
    return [m for m in movements if start <= m.period_date <= end]


def consumption_of(movements: list[Movement]) -> float:
    return round2(
        -sum(m.net_amount for m in movements if m.group == CategoryGroup.EXPENSE)
    )


def summarize(movements: list[Movement], days: int) -> SpendingTotals:
    income = round2(
        sum(m.net_amount for m in movements if m.group == CategoryGroup.INCOME)
    )
    consumption = consumption_of(movements)
    invested = round2(
        -sum(m.net_amount for m in movements if m.group == CategoryGroup.INVESTMENT)
    )
    saved = round2(income - consumption)
    return SpendingTotals(
        income=income,
        consumption=consumption,
        invested=invested,
        saved=saved,
        savings_rate_pct=pct1(saved / income * 100) if income > 0 else None,
        avg_daily_consumption=round2(consumption / max(1, days)),
        reimbursed=round2(
            sum(
                m.net_amount - m.amount
                for m in movements
                if m.group == CategoryGroup.EXPENSE
            )
        ),
    )


def _by_category(
    current: list[Movement], previous: list[Movement], group: CategoryGroup
) -> list[CategoryTotal]:
    sign = 1 if group == CategoryGroup.INCOME else -1

    def totals(movements: list[Movement]) -> dict[str, list]:
        result: dict[str, list] = defaultdict(lambda: [0.0, 0])
        for movement in movements:
            if movement.group == group:
                result[movement.category][0] += movement.net_amount * sign
                result[movement.category][1] += 1
        return result

    now, before = totals(current), totals(previous)
    whole = sum(total for total, _ in now.values()) or 1
    items = []
    for category, (total, count) in now.items():
        old = round2(before[category][0]) if category in before else 0.0
        items.append(
            CategoryTotal(
                category=category,
                total=round2(total),
                count=count,
                pct=pct1(total / whole * 100),
                previous_total=old,
                change_pct=pct1((total - old) / abs(old) * 100) if old else None,
            )
        )
    return sorted(items, key=lambda c: c.total, reverse=True)


def rule_50_30_20(movements: list[Movement], income: float) -> dict[str, RuleBucket]:
    needs = wants = 0.0
    for movement in movements:
        if movement.group == CategoryGroup.EXPENSE:
            if rule_bucket(movement.category) == RuleBucketName.NEEDS:
                needs -= movement.net_amount
            else:
                wants -= movement.net_amount
    values = {
        RuleBucketName.NEEDS: needs,
        RuleBucketName.WANTS: wants,
        # What is not consumed, whether it was invested or stays as cash
        RuleBucketName.SAVINGS: income - needs - wants,
    }
    base = income if income > 0 else (needs + wants) or 1
    return {
        bucket.value: RuleBucket(
            value=round2(value),
            pct_of_income=pct1(value / base * 100),
            target_pct=RULE_TARGETS[bucket],
        )
        for bucket, value in values.items()
    }


def budget_status(
    movements: list[Movement], budgets: list[ExpenseBudget], start: date, end: date
) -> list[BudgetStatus]:
    months = max(1, (end.year - start.year) * 12 + end.month - start.month + 1)
    result = []
    for item in budgets:
        spent = round2(
            -sum(
                m.net_amount
                for m in movements
                if m.category == item.category and m.amount < 0
            )
        )
        budget = round2(item.amount * months)
        result.append(
            BudgetStatus(
                category=item.category,
                monthly_budget=item.amount,
                budget=budget,
                spent=spent,
                remaining=round2(budget - spent),
                pct_used=pct1(spent / budget * 100) if budget > 0 else 0.0,
            )
        )
    return sorted(result, key=lambda b: b.budget, reverse=True)


# Bought when needed: only a fixed price every month makes them a subscription
_OCCASIONAL_CATEGORIES = frozenset(
    {
        "transport",
        "groceries",
        "restaurants",
        "leisure",
        "shopping",
        "health",
        "cashWithdrawal",
        FAMILY_FRIENDS,
    }
)
_MIN_OCCASIONAL_AMOUNT = 5
SETTLED_DEVIATION = 0.05
_BILLED_CATEGORIES = frozenset(
    {"housing", "utilities", "subscriptions", "softwareAi", "insurance", "debt"}
)


def recurring_charges(movements: list[Movement], today: date) -> list[RecurringCharge]:
    since = add_months(today, -RECURRING_MONTHS)
    # By category too: rent and dinners may go to the same person
    groups: dict[tuple, list[Movement]] = defaultdict(list)
    for movement in movements:
        if (
            movement.group == CategoryGroup.EXPENSE
            and since <= movement.date <= today
            and len(movement.party_key) >= 3
            and movement.net_amount < 0
        ):
            groups[movement.party_key, movement.category].append(movement)

    result = []
    for (key, category), group in groups.items():
        group.sort(key=lambda m: m.date)
        months = {m.date.strftime("%Y-%m") for m in group}
        # One charge a month: a shop visited every week is not a fixed expense
        if len(months) < 2 or len(group) > len(months) + 1:
            continue
        # The bill is the regular thing; what others pay back may change
        amounts = [-m.amount for m in group]
        middle = median(amounts)
        gaps = [(b.date - a.date).days for a, b in zip(group, group[1:])]
        if not 20 <= median(gaps) <= 40:
            continue
        # The last one may have gone up; the rest have to look alike
        base = amounts[:-1] if len(amounts) > 2 else amounts
        occasional = category in _OCCASIONAL_CATEGORIES
        margin = 0.01 if occasional else RECURRING_MAX_DEVIATION
        regular = max(abs(a - middle) for a in base) <= middle * margin
        # The plan may have changed: what counts is what is paid now
        settled = (
            category in _BILLED_CATEGORIES
            and len(amounts) > 2
            and (abs(amounts[-1] - amounts[-2]) <= amounts[-1] * SETTLED_DEVIATION)
        )
        if not regular and not settled:
            continue
        if occasional and middle < _MIN_OCCASIONAL_AMOUNT:
            continue
        last = group[-1]
        if (today - last.date).days > 45:
            continue
        result.append(
            RecurringCharge(
                name=last.party or last.concept,
                key=key,
                category=last.category,
                avg_amount=round2(-sum(m.net_amount for m in group) / len(group)),
                last_amount=round2(-last.net_amount),
                months_seen=len(months),
                last_date=last.date,
                next_date=add_months(last.date, 1),
            )
        )
    return sorted(result, key=lambda r: r.last_amount, reverse=True)


def _main_category(movements: list[Movement]) -> str:
    """The same person may be paid the rent and a dinner."""
    totals: dict[str, float] = defaultdict(float)
    for movement in movements:
        totals[movement.category] += abs(movement.net_amount)
    return max(totals, key=lambda c: totals[c])


def merchant_totals(movements: list[Movement], limit: int) -> list[MerchantTotal]:
    groups: dict[str, list[Movement]] = defaultdict(list)
    for movement in movements:
        if movement.group == CategoryGroup.EXPENSE:
            groups[movement.party_key].append(movement)
    totals = [
        MerchantTotal(
            name=group[0].party or group[0].concept,
            category=_main_category(group),
            total=consumption_of(group),
            count=len(group),
        )
        for group in groups.values()
    ]
    return sorted(totals, key=lambda m: m.total, reverse=True)[:limit]


def monthly_points(
    movements: list[Movement], today: date, months: int
) -> list[MonthPoint]:
    first = today.replace(day=1)
    result = []
    for offset in range(months - 1, -1, -1):
        start = add_months(first, -offset)
        end = add_months(start, 1) - timedelta(days=1)
        group = in_range(movements, start, end)
        totals = summarize(group, 1)
        categories: dict[str, float] = defaultdict(float)
        for movement in group:
            if movement.group == CategoryGroup.EXPENSE:
                categories[movement.category] -= movement.net_amount
        result.append(
            MonthPoint(
                month=start.strftime("%Y-%m"),
                income=totals.income,
                consumption=totals.consumption,
                invested=totals.invested,
                saved=totals.saved,
                by_category={
                    c: round2(v)
                    for c, v in sorted(
                        categories.items(), key=lambda i: i[1], reverse=True
                    )
                },
            )
        )
    return result


def _daily(movements: list[Movement], start: date, end: date) -> list[DayPoint]:
    days: dict[date, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for movement in movements:
        if movement.group == CategoryGroup.INCOME:
            days[movement.period_date][0] += movement.net_amount
        elif movement.group == CategoryGroup.EXPENSE:
            days[movement.period_date][1] -= movement.net_amount
    return [
        DayPoint(
            date=(day := start + timedelta(days=i)),
            income=round2(days[day][0]) if day in days else 0.0,
            expenses=round2(days[day][1]) if day in days else 0.0,
        )
        for i in range((end - start).days + 1)
    ]


def data_quality(
    ledger: Ledger, current: list[Movement], start: date, end: date, today: date
) -> DataQuality:
    expenses = [m for m in current if m.group == CategoryGroup.EXPENSE]
    unknown = [m for m in expenses if m.category == UNCATEGORIZED]
    whole = consumption_of(expenses)
    days = [m.date for m in ledger.movements]
    ids = {m.id for m in current}
    return DataQuality(
        first_movement=min(days, default=None),
        complete_since=covered_since(ledger.movements, today),
        last_movement=max(days, default=None),
        uncategorized_count=len(unknown),
        uncategorized_pct=pct1(consumption_of(unknown) / whole * 100)
        if whole > 0
        else 0.0,
        pending_suggestions=sum(1 for s in ledger.suggestions if s.expense_id in ids),
        excluded_count=sum(
            1 for m in in_range(ledger.movements, start, end) if m.excluded
        ),
    )


def previous_period(start: date, end: date) -> tuple[date, date]:
    """Same days of the months before, so a paycheck or a rent on the 1st is
    compared with another one. Other ranges use the days right before."""
    if start.day != 1:
        length = end - start
        return start - length - timedelta(days=1), start - timedelta(days=1)
    months = (end.year - start.year) * 12 + end.month - start.month + 1
    is_month_end = (end + timedelta(days=1)).day == 1
    last = start - timedelta(days=1) if is_month_end else add_months(end, -months)
    return add_months(start, -months), last


def analyze(
    ledger: Ledger, config: ExpenseAnalysisConfig, query: SpendingQuery, today: date
) -> SpendingAnalysis:
    start, end = query.from_date, query.to_date
    days = (end - start).days + 1
    movements = counted(ledger, query.business)
    current = in_range(movements, start, end)
    before = previous_period(start, end)
    since = covered_since(ledger.movements, today)
    comparable = since is not None and before[0] >= since - timedelta(
        days=COVERAGE_MARGIN_DAYS
    )
    previous = in_range(movements, *before) if comparable else []
    totals = summarize(current, days)
    first, last = max(start, since or start), min(end, today)
    if first <= last:
        # Days without data would make the average look low
        totals.avg_daily_consumption = round2(
            consumption_of(in_range(current, first, last)) / ((last - first).days + 1)
        )
    recurring = recurring_charges(movements, today)

    # Charts follow the selected category; totals always show the whole period
    focus = (
        [m for m in movements if m.category == query.category]
        if query.category
        else movements
    )
    heatmap: dict[str, float] = defaultdict(float)
    for movement in focus:
        if movement.group == CategoryGroup.EXPENSE and (
            movement.period_date.year == end.year
        ):
            heatmap[movement.period_date.isoformat()] -= movement.net_amount

    return SpendingAnalysis(
        currency=query.currency,
        from_date=start,
        to_date=end,
        entities=sorted({m.entity_name for m in ledger.movements if m.entity_name}),
        totals=totals,
        previous=summarize(previous, (before[1] - before[0]).days + 1)
        if comparable
        else None,
        by_category=_by_category(current, previous, CategoryGroup.EXPENSE),
        income_by_category=_by_category(current, previous, CategoryGroup.INCOME),
        rule_50_30_20=rule_50_30_20(current, totals.income),
        budgets=budget_status(current, config.budgets, start, end),
        recurring=recurring,
        recurring_monthly_total=round2(sum(r.last_amount for r in recurring)),
        top_merchants=merchant_totals(in_range(focus, start, end), TOP_MERCHANTS),
        evolution=monthly_points(movements, today, EVOLUTION_MONTHS),
        data_quality=data_quality(ledger, current, start, end, today),
        daily=_daily(in_range(focus, start, end), start, end),
        year_heatmap={d: round2(v) for d, v in sorted(heatmap.items()) if v > 0},
    )


def covered_since(movements: list[Movement], today: date) -> Optional[date]:
    """First day with data of every bank used to spend. Banks share different
    lengths of history, and a month without the main one looks cheap."""
    recent = [
        m
        for m in movements
        if m.group == CategoryGroup.EXPENSE
        and today - timedelta(days=COVERAGE_DAYS) <= m.date <= today
    ]
    whole = -sum(m.amount for m in recent)
    if whole <= 0:
        return min((m.date for m in movements), default=None)
    spent: dict[Optional[UUID], float] = defaultdict(float)
    for movement in recent:
        spent[movement.entity_id] -= movement.amount
    main = {e for e, amount in spent.items() if amount >= whole * MAIN_BANK_SHARE}
    starts: dict[Optional[UUID], date] = {}
    for movement in movements:
        if movement.entity_id in main:
            known = starts.get(movement.entity_id, movement.date)
            starts[movement.entity_id] = min(known, movement.date)
    return max(starts.values())


def baseline_months(movements: list[Movement], today: date) -> list[MonthPoint]:
    """Last complete months in which every main bank has data."""
    first = covered_since(movements, today)
    if first is None:
        return []
    current = today.strftime("%Y-%m")
    return [
        point
        for point in monthly_points(movements, today, BASELINE_MONTHS + 1)
        if point.month != current
        and date.fromisoformat(f"{point.month}-01") + timedelta(days=5) >= first
    ]


def review(ledger: Ledger, start: date, end: date) -> SpendingReview:
    movements = in_range(counted(ledger), start, end)
    by_id = {m.id: m for m in ledger.movements}
    suggestions = [
        ReviewSuggestion(
            match=s, inflow=by_id[s.inflow_id], expense=by_id[s.expense_id]
        )
        for s in ledger.suggestions
        # The expense may have been split since
        if s.expense_id in by_id
        and s.inflow_id in by_id
        and start <= by_id[s.expense_id].period_date <= end
    ]
    suggested = {s.inflow.id for s in suggestions}

    groups: dict[str, list[Movement]] = defaultdict(list)
    for movement in movements:
        if movement.category == UNCATEGORIZED and not movement.parent_id:
            groups[movement.party_key].append(movement)
    merchants = [
        ReviewMerchant(
            name=group[0].party or group[0].concept,
            key=key,
            count=len(group),
            total=consumption_of(group),
            suggested_category=None,
            last_date=max(m.date for m in group),
            movement_ids=[m.id for m in group],
        )
        for key, group in groups.items()
    ]
    return SpendingReview(
        merchants=sorted(merchants, key=lambda m: m.total, reverse=True),
        suggestions=sorted(suggestions, key=lambda s: s.match.score, reverse=True),
        unmatched_received=[
            m
            for m in movements
            if (
                m.category == BIZUM_RECEIVED
                or (m.category == OTHER_INCOME and m.confidence < REVIEW_CONFIDENCE)
            )
            and m.source not in _DECIDED
            and m.id not in suggested
        ],
        unclear=[
            m
            for m in movements
            if m.category == FAMILY_FRIENDS
            and m.source not in _DECIDED
            and m.confidence < REVIEW_CONFIDENCE
            and -m.net_amount >= REVIEW_PERSON_AMOUNT
        ],
    )


def business_summary(
    ledger: Ledger, currency: str, start: date, end: date
) -> BusinessSummary:
    movements = in_range(counted(ledger), start, end)
    marked = [m for m in movements if m.business]
    expenses = [m for m in marked if m.group == CategoryGroup.EXPENSE]
    totals: dict[str, float] = defaultdict(float)
    for movement in expenses:
        totals[movement.category] -= movement.net_amount
    return BusinessSummary(
        currency=currency,
        from_date=start,
        to_date=end,
        invoiced_received=round2(
            sum(m.net_amount for m in marked if m.category == INVOICES)
        ),
        expenses=consumption_of(expenses),
        by_category={c: round2(v) for c, v in totals.items()},
        movements=marked,
        candidates=[
            m
            for m in movements
            if not m.business
            and m.category in ("softwareAi", "services", "taxes")
            and not is_fine(m.party, m.concept)
        ],
    )
