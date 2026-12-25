from datetime import date, datetime
from typing import Annotated, Literal, Optional

from dateutil.relativedelta import relativedelta
from dateutil.tz import tzlocal
from domain.labeling import normalize_text
from domain.spending.analysis import SpendingQuery
from domain.spending.categories import (
    ALL_CATEGORIES,
    CATEGORY_CRITERIA,
    CONSUMPTION_CATEGORIES,
    INFLOW_CATEGORIES,
    OUTFLOW_CATEGORIES,
    category_group,
    rule_bucket,
)
from domain.spending.changes import (
    BudgetChange,
    BusinessChange,
    CategoryAssignment,
    ExclusionChange,
    MatchDecision,
    PocketChange,
    SpendingChange,
    SplitChange,
    SplitPart,
)
from domain.spending.ledger import Movement
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field

from infrastructure.mcp.registry import ToolRegistry
from infrastructure.mcp.tools.common import (
    CurrencyCode,
    EntityIds,
    FromDate,
    Page,
    ToDate,
    resolve_currency,
)
from infrastructure.mcp.use_cases import McpUseCases

MAX_SPENDING_RANGE_DAYS = 3660
MAX_ASSIGNMENTS = 200
# Every spending tool lives in one category, so the user can allow changes here
# and keep the rest of the data read-only
CATEGORY = "activity_labels"

AnyCategory = Literal[ALL_CATEGORIES]
AssignableCategory = Literal[
    tuple(dict.fromkeys(OUTFLOW_CATEGORIES + INFLOW_CATEGORIES))
]
OutflowCategory = Literal[OUTFLOW_CATEGORIES]
BudgetCategory = Literal[CONSUMPTION_CATEGORIES]
MovementId = Annotated[
    str, Field(min_length=1, description="Movement id from list_spending_movements.")
]
BusinessFilter = Annotated[
    Optional[bool],
    Field(
        description="True for the user's business only, false for personal only. Omit for both."
    ),
]


class CategoryAssignmentInput(BaseModel):
    movement_id: MovementId
    category: AssignableCategory
    remember: Optional[bool] = Field(
        default=None,
        description="Apply it to every past and future movement of the same merchant or person. Defaults to true for purchases in shops and false otherwise.",
    )


class SplitPartInput(BaseModel):
    category: OutflowCategory
    amount: float = Field(gt=0, description="Positive amount of this part.")
    note: Optional[str] = Field(default=None, max_length=200)


def _resolve_range(from_date: Optional[date], to_date: Optional[date]):
    end = to_date or datetime.now(tzlocal()).date()
    start = from_date or end.replace(day=1)
    if start > end:
        raise ToolError("from_date must be before or equal to to_date.")
    if (end - start).days > MAX_SPENDING_RANGE_DAYS:
        raise ToolError("Date range is too large, max 10 years.")
    return start, end


def _movement(movement: Movement) -> dict:
    result = {
        "id": movement.id,
        "date": movement.date,
        "amount": movement.amount,
        "category": movement.category,
        "group": movement.group,
        "category_source": movement.source,
        "confidence": movement.confidence,
        "bank": movement.entity_name,
        "kind": movement.kind,
        "merchant": movement.merchant,
        "person": movement.person,
        "note": movement.note,
    }
    if movement.net_amount != movement.amount:
        result["net_amount"] = movement.net_amount
    if movement.period_date != movement.date:
        result["counts_for"] = movement.period_date
    if movement.party is None:
        result["concept"] = movement.concept
    if movement.matches:
        result["matches"] = movement.matches
    for flag in ("business", "excluded"):
        if getattr(movement, flag):
            result[flag] = True
    return result


def register(registry: ToolRegistry, ucs: McpUseCases):
    async def query(from_date, to_date, currency, entities=None, **filters):
        start, end = _resolve_range(from_date, to_date)
        return SpendingQuery(
            currency=await resolve_currency(ucs, currency),
            from_date=start,
            to_date=end,
            entities=entities,
            **filters,
        )

    @registry.read("Get financial overview", category=CATEGORY)
    async def get_financial_overview(currency: CurrencyCode = None):
        """Whole financial picture in one call, for advice on saving, spending or investing: net worth, cash (with savings spaces the bank does not share), this month, average of the last complete months, end-of-month forecast, months of runway, emergency fund target, investable cash, alerts and bank consents about to expire. `investable_cash` is only cash minus the emergency fund the user chose: it ignores planned purchases, debts and taxes on invoices, so check them before suggesting an amount. A savings pocket with `is_minimum` holds at least that; ask the user for the real balance."""
        return await ucs.spending.overview(await resolve_currency(ucs, currency))

    @registry.read("Get spending analysis", category=CATEGORY)
    async def get_spending_analysis(
        from_date: FromDate = None,
        to_date: ToDate = None,
        entities: EntityIds = None,
        currency: CurrencyCode = None,
        business: BusinessFilter = None,
    ):
        """Income, spending and saving of a period against the previous one (the same days of the months before, when it starts on the 1st), same figures as the app: by category, 50/30/20 rule, budgets, fixed monthly charges, top merchants and 12-month evolution. Defaults to the current month. `consumption` is what was really spent: own transfers and investments are left out and what friends or shops paid back is already discounted (`reimbursed`). `saved` = income - consumption, `invested` is part of it. A paycheck received in the last 5 days of a month counts for the next one. Percentages are 0-100. Check data_quality first: with a high uncategorized_pct or a recent first_movement, say that conclusions are provisional."""
        result = await ucs.spending.analyze(
            await query(from_date, to_date, currency, entities, business=business)
        )
        # Only charts need them
        result.daily = []
        result.year_heatmap = {}
        return result

    @registry.read("Get spending trends", category=CATEGORY)
    async def get_spending_trends(
        months: Annotated[int, Field(ge=1, le=60)] = 12,
        to_date: ToDate = None,
        entities: EntityIds = None,
        currency: CurrencyCode = None,
        business: BusinessFilter = None,
    ):
        """Income, consumption, invested, saved and spending by category of each month. Months before data_quality.first_movement of get_spending_analysis are empty because there is no data, not because nothing was spent."""
        return await ucs.spending.trends(
            await query(None, to_date, currency, entities, business=business), months
        )

    @registry.read("Get spending insights", category=CATEGORY)
    async def get_spending_insights(currency: CurrencyCode = None):
        """What deserves attention now: end-of-month forecast, charges expected in the next month, and alerts (budgets, price rises, new subscriptions, possible duplicates, unusual expenses, categories above average, invoices that may carry taxes). `amount` is the current value and `reference` what it is compared with."""
        return await ucs.spending.insights(await resolve_currency(ucs, currency))

    @registry.read("List spending movements", category=CATEGORY)
    async def list_spending_movements(
        from_date: FromDate = None,
        to_date: ToDate = None,
        categories: Annotated[
            Optional[list[AnyCategory]], Field(description="Filter by category.")
        ] = None,
        search: Annotated[
            Optional[str],
            Field(description="Text in the merchant, person, note or concept."),
        ] = None,
        min_amount: Annotated[
            Optional[float], Field(ge=0, description="Minimum amount, unsigned.")
        ] = None,
        entities: EntityIds = None,
        currency: CurrencyCode = None,
        business: BusinessFilter = None,
        page: Page = 1,
        limit: Annotated[int, Field(ge=1, le=200)] = 100,
    ):
        """Bank movements behind the analysis, newest first. Negative amounts are outflows. `net_amount` appears when part was paid back, and `matches` says by which movement. `category_source` tells where the category comes from: user, merchant (learned), rule (built in), label, match, type or none. Defaults to the current month."""
        base = await query(from_date, to_date, currency, entities, business=business)
        words = normalize_text(search) if search else None
        found = [
            m
            for m in await ucs.spending.movements(base)
            if (not categories or m.category in categories)
            and (min_amount is None or abs(m.amount) >= min_amount)
            and (
                not words
                or words in normalize_text(" ".join(filter(None, [m.concept, m.party])))
            )
        ]
        offset = (page - 1) * limit
        return {
            "from_date": base.from_date,
            "to_date": base.to_date,
            "total_count": len(found),
            "net_total": round(sum(m.net_amount for m in found if not m.excluded), 2),
            "page": page,
            "has_more": offset + limit < len(found),
            "movements": [_movement(m) for m in found[offset : offset + limit]],
        }

    @registry.read("Get spending review", category=CATEGORY)
    async def get_spending_review(
        from_date: FromDate = None,
        to_date: ToDate = None,
        currency: CurrencyCode = None,
    ):
        """What is waiting for a decision, last 3 months by default: uncategorized merchants, probable reimbursements (score 0-1) to confirm or reject, money received from people that matches nothing, and large payments to people with no purpose. Propose answers to the user using get_spending_profile, and save them only after they agree."""
        end = to_date or datetime.now(tzlocal()).date()
        start = from_date or end - relativedelta(months=3)
        result = await ucs.spending.review(await query(start, end, currency))
        return {
            "uncategorized_merchants": result.merchants,
            "suggested_reimbursements": [
                {
                    "score": s.match.score,
                    "reason": s.match.reason,
                    "amount": s.match.amount,
                    "received": _movement(s.inflow),
                    "expense": _movement(s.expense),
                }
                for s in result.suggestions
            ],
            "unmatched_received": [_movement(m) for m in result.unmatched_received],
            "unclear_payments": [_movement(m) for m in result.unclear],
        }

    @registry.read("Get spending profile", category=CATEGORY)
    async def get_spending_profile():
        """How this household classifies spending: categories with their criteria and 50/30/20 bucket, notes written by the user, categories learned per merchant, budgets, next month's plan and emergency fund. Read it before categorizing or advising."""
        config = await ucs.spending.config()
        return {
            "categories": [
                {
                    "id": category,
                    "group": category_group(category),
                    "bucket": rule_bucket(category)
                    if category in OUTFLOW_CATEGORIES
                    else None,
                    "criteria": CATEGORY_CRITERIA[category],
                }
                for category in ALL_CATEGORIES
            ],
            "household_notes": config.context,
            "learned_merchants": {r.merchant: r.category for r in config.merchantRules},
            "business_merchants": config.businessMerchants,
            "monthly_budgets": config.budgets,
            "next_month_plan": {
                "incomes": config.planIncomes,
                "expenses": config.planBudgets,
            },
            "emergency_fund_months": config.emergencyMonths,
        }

    @registry.read("Get business summary", category=CATEGORY)
    async def get_business_summary(
        from_date: FromDate = None,
        to_date: ToDate = None,
        currency: CurrencyCode = None,
    ):
        """Invoices received and expenses marked as business in a period, this quarter by default, plus unmarked candidates. Amounts are bank movements with taxes included, not a tax return, and being marked does not make an expense deductible: that depends on the invoice and the rules, and should be checked with a tax adviser."""
        end = to_date or datetime.now(tzlocal()).date()
        start = from_date or date(end.year, (end.month - 1) // 3 * 3 + 1, 1)
        start, end = _resolve_range(start, end)
        result = await ucs.spending.business(
            await resolve_currency(ucs, currency), start, end
        )
        return {
            "currency": result.currency,
            "from_date": start,
            "to_date": end,
            "invoiced_received": result.invoiced_received,
            "expenses": result.expenses,
            "by_category": result.by_category,
            "movements": [_movement(m) for m in result.movements],
            "candidates": [_movement(m) for m in result.candidates],
        }

    @registry.write("Categorize spending movements", category=CATEGORY, idempotent=True)
    async def categorize_spending_movements(
        assignments: Annotated[
            list[CategoryAssignmentInput],
            Field(min_length=1, max_length=MAX_ASSIGNMENTS),
        ],
    ):
        """Set the category of movements and, for shops, remember it for the merchant: one assignment per merchant is enough. Read get_spending_profile first and leave uncategorized what is not clear."""
        await ucs.spending.update(
            SpendingChange(
                categories=[CategoryAssignment(**a.model_dump()) for a in assignments]
            )
        )
        return {"categorized": len(assignments)}

    @registry.write("Match spending reimbursement", category=CATEGORY, idempotent=True)
    async def match_spending_reimbursement(
        received_id: MovementId,
        expense_id: Annotated[
            Optional[str],
            Field(
                description="Expense it pays back. Omit it to say it is not a reimbursement."
            ),
        ] = None,
        forget: Annotated[
            bool, Field(description="Undo a previous decision about it.")
        ] = False,
    ):
        """Say which expense some received money pays back, so only the own part counts as spending."""
        await ucs.spending.update(
            SpendingChange(matches=[MatchDecision(received_id, expense_id, forget)])
        )
        return {"received_id": received_id, "expense_id": expense_id}

    @registry.write("Split spending movement", category=CATEGORY, idempotent=True)
    async def split_spending_movement(
        movement_id: MovementId,
        parts: Annotated[
            list[SplitPartInput],
            Field(max_length=20, description="Parts, or an empty list to undo it."),
        ],
    ):
        """Split an expense into parts with different categories, e.g. a cash withdrawal. What the parts do not cover keeps its category."""
        await ucs.spending.update(
            SpendingChange(
                splits=[
                    SplitChange(
                        movement_id, [SplitPart(**p.model_dump()) for p in parts]
                    )
                ]
            )
        )
        return {"movement_id": movement_id, "parts": len(parts)}

    @registry.write("Exclude spending movement", category=CATEGORY, idempotent=True)
    async def exclude_spending_movement(
        movement_id: MovementId,
        excluded: Annotated[
            bool, Field(description="False to count the movement again.")
        ] = True,
    ):
        """Leave a movement out of every spending figure, or count it again. The movement itself is kept."""
        await ucs.spending.update(
            SpendingChange(exclusions=[ExclusionChange(movement_id, excluded)])
        )
        return {"movement_id": movement_id, "excluded": excluded}

    @registry.write("Mark business movement", category=CATEGORY, idempotent=True)
    async def mark_business_movement(
        movement_id: MovementId,
        business: bool = True,
        remember: Annotated[
            bool, Field(description="Do the same with the whole merchant.")
        ] = False,
    ):
        """Mark a movement as part of the user's own business, or as personal. It does not change its category."""
        await ucs.spending.update(
            SpendingChange(business=[BusinessChange(movement_id, business, remember)])
        )
        return {"movement_id": movement_id, "business": business}

    @registry.write("Set spending budget", category=CATEGORY, idempotent=True)
    async def set_spending_budget(
        category: BudgetCategory,
        monthly_amount: Annotated[
            Optional[float],
            Field(gt=0, description="Monthly budget. Omit to remove it."),
        ] = None,
        next_month_plan: Annotated[
            bool,
            Field(description="Change next month's plan instead of the budget."),
        ] = False,
    ):
        """Set or remove the monthly budget of a category."""
        config = await ucs.spending.update(
            SpendingChange(
                budgets=[BudgetChange(category, monthly_amount, next_month_plan)]
            )
        )
        return {"budgets": config.planBudgets if next_month_plan else config.budgets}

    @registry.write("Set spending preferences", category=CATEGORY, idempotent=True)
    async def set_spending_preferences(
        household_notes: Annotated[
            Optional[str],
            Field(max_length=10_000, description="Replaces the whole text."),
        ] = None,
        investment_notes: Annotated[
            Optional[str],
            Field(
                max_length=10_000,
                description="Goals and rules of the portfolio. Replaces the whole text.",
            ),
        ] = None,
        emergency_fund_months: Annotated[Optional[float], Field(ge=0, le=36)] = None,
        savings_pocket: Annotated[
            Optional[str],
            Field(description="Name of a savings space, see get_financial_overview."),
        ] = None,
        savings_pocket_balance: Annotated[
            Optional[float],
            Field(ge=0, description="Its balance today, as told by the user."),
        ] = None,
    ):
        """Change the notes used to classify, the months of spending kept as emergency fund, or the current balance of a savings space the bank does not share. Later transfers update that balance."""
        if (savings_pocket is None) != (savings_pocket_balance is None):
            raise ToolError("savings_pocket and savings_pocket_balance go together.")
        config = await ucs.spending.update(
            SpendingChange(
                context=household_notes,
                investment_notes=investment_notes,
                emergency_months=emergency_fund_months,
                pockets=[PocketChange(savings_pocket, savings_pocket_balance)]
                if savings_pocket
                else [],
            )
        )
        return {
            "household_notes": config.context,
            "investment_notes": config.investmentNotes,
            "emergency_fund_months": config.emergencyMonths,
            "savings_pockets": config.savingsPockets,
        }
