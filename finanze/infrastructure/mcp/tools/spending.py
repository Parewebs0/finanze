from datetime import datetime
from typing import Annotated, Literal, Optional

from dateutil.tz import tzlocal
from domain.categorizer import CATEGORY_CRITERIA
from domain.expense_analysis import (
    EXPENSE_CATEGORIES,
    INCOME_CATEGORIES,
    CategorizeMovement,
    ExpenseAnalysisQuery,
    ExpenseConfigChange,
    ExpenseMovementsQuery,
    SplitMovementPart,
    rule_bucket,
)
from domain.settings import ExpenseAnalysisConfig, ExpenseBudget, SettingsSection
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

ExpenseCategory = Literal[EXPENSE_CATEGORIES]
SpendingCategory = Literal[INCOME_CATEGORIES + EXPENSE_CATEGORIES]
MovementId = Annotated[
    str, Field(min_length=1, description="Movement id from list_spending_movements.")
]


class CategoryAssignment(BaseModel):
    movement_id: MovementId
    category: ExpenseCategory


class SplitPart(BaseModel):
    category: ExpenseCategory
    amount: float = Field(gt=0, description="Positive amount of this part.")
    note: Optional[str] = Field(default=None, max_length=200)


def _resolve_range(from_date, to_date):
    today = datetime.now(tzlocal()).date()
    end = to_date or today
    start = from_date or end.replace(day=1)
    if start > end:
        raise ToolError("from_date must be before or equal to to_date.")
    if (end - start).days > MAX_SPENDING_RANGE_DAYS:
        raise ToolError("Date range is too large, max 10 years.")
    return start, end


def register(registry: ToolRegistry, ucs: McpUseCases):
    @registry.read("Get spending analysis", category="activity_labels")
    async def get_spending_analysis(
        from_date: FromDate = None,
        to_date: ToDate = None,
        entities: EntityIds = None,
        currency: CurrencyCode = None,
    ):
        """Full spending analysis of the bank accounts, the same one shown in the app's Analysis page: totals against the previous period, spending by category, 50/30/20 rule, budgets, recurring charges, top merchants, 12-month evolution and next month's plan. Defaults to the current month. Prefer it over get_cashflow for questions about expenses. In totals, `expenses` includes own transfers and investments while `consumption` does not. A paycheck received in the last 5 days of a month counts for the next month. If uncategorized_total is a relevant share of expenses, say so before drawing conclusions. Percentages are 0-100."""
        start, end = _resolve_range(from_date, to_date)
        return await ucs.get_expense_analysis.execute(
            ExpenseAnalysisQuery(
                currency=await resolve_currency(ucs, currency),
                from_date=start,
                to_date=end,
                entities=entities,
            )
        )

    @registry.read("List spending movements", category="activity_labels")
    async def list_spending_movements(
        from_date: FromDate = None,
        to_date: ToDate = None,
        categories: Annotated[
            Optional[list[SpendingCategory]],
            Field(description="Filter by spending category, e.g. uncategorized."),
        ] = None,
        search: Annotated[
            Optional[str], Field(description="Text to find in the concept.")
        ] = None,
        entities: EntityIds = None,
        currency: CurrencyCode = None,
        include_excluded: Annotated[
            bool, Field(description="Include movements the user left out.")
        ] = False,
        page: Page = 1,
        limit: Annotated[int, Field(ge=1, le=200)] = 100,
    ):
        """List the bank movements behind the spending analysis, newest first, with their category and id. Negative amounts are outflows. Defaults to the current month."""
        start, end = _resolve_range(from_date, to_date)
        movements = await ucs.get_expense_movements.execute(
            ExpenseMovementsQuery(
                currency=await resolve_currency(ucs, currency),
                from_date=start,
                to_date=end,
                entities=entities,
                categories=categories,
                search=search,
                include_excluded=include_excluded,
            )
        )
        offset = (page - 1) * limit
        return {
            "from_date": start,
            "to_date": end,
            "total_count": len(movements),
            "total_amount": round(sum(m.amount for m in movements), 2),
            "page": page,
            "has_more": offset + limit < len(movements),
            "movements": movements[offset : offset + limit],
        }

    @registry.read("Get spending profile", category="activity_labels")
    async def get_spending_profile():
        """Get what is needed to categorize and advise on spending: the categories with their criteria and 50/30/20 bucket, the household notes written by the user, the monthly budgets and next month's plan. Read it before categorizing movements."""
        settings = await ucs.get_settings.execute({SettingsSection.EXPENSE_ANALYSIS})
        config = settings.expenseAnalysis or ExpenseAnalysisConfig()
        return {
            "expense_categories": [
                {
                    "id": category,
                    "bucket": rule_bucket(category),
                    "criteria": CATEGORY_CRITERIA.get(category),
                }
                for category in EXPENSE_CATEGORIES
            ],
            "income_categories": list(INCOME_CATEGORIES),
            "household_notes": config.context,
            "monthly_budgets": config.budgets,
            "next_month_plan": {
                "incomes": config.planIncomes,
                "expenses": config.planBudgets,
            },
        }

    @registry.write(
        "Categorize spending movements", category="activity_labels", idempotent=True
    )
    async def categorize_spending_movements(
        assignments: Annotated[
            list[CategoryAssignment], Field(min_length=1, max_length=MAX_ASSIGNMENTS)
        ],
    ):
        """Set the spending category of outgoing movements. Read get_spending_profile first and leave uncategorized what is not clear. Income is classified automatically and cannot be changed."""
        await ucs.update_expense_analysis.execute(
            ExpenseConfigChange(
                categorize=[
                    CategorizeMovement(movement_id=a.movement_id, category=a.category)
                    for a in assignments
                ]
            )
        )
        return {"categorized": len(assignments)}

    @registry.write(
        "Split spending movement", category="activity_labels", idempotent=True
    )
    async def split_spending_movement(
        movement_id: MovementId,
        parts: Annotated[
            list[SplitPart],
            Field(max_length=20, description="Parts, or an empty list to undo it."),
        ],
    ):
        """Split an outgoing movement into parts with different categories, e.g. a cash withdrawal. What the parts do not cover counts as cashWithdrawal."""
        await ucs.update_expense_analysis.execute(
            ExpenseConfigChange(
                split_id=movement_id,
                split_parts=[SplitMovementPart(**part.model_dump()) for part in parts],
            )
        )
        return {"movement_id": movement_id, "parts": len(parts)}

    @registry.write(
        "Exclude spending movement", category="activity_labels", idempotent=True
    )
    async def exclude_spending_movement(
        movement_id: MovementId,
        excluded: Annotated[
            bool, Field(description="False to count the movement again.")
        ] = True,
    ):
        """Leave a movement out of the spending analysis, or count it again. The movement itself is kept."""
        change = (
            ExpenseConfigChange(exclude=[movement_id])
            if excluded
            else ExpenseConfigChange(include=[movement_id])
        )
        await ucs.update_expense_analysis.execute(change)
        return {"movement_id": movement_id, "excluded": excluded}

    @registry.write("Set spending budget", category="budget", idempotent=True)
    async def set_spending_budget(
        category: ExpenseCategory,
        monthly_amount: Annotated[
            Optional[float],
            Field(gt=0, description="Monthly budget. Omit to remove it."),
        ] = None,
        next_month_plan: Annotated[
            bool,
            Field(description="Change next month's plan instead of the budget."),
        ] = False,
    ):
        """Set or remove the monthly budget of a spending category."""
        change = (
            ExpenseConfigChange(remove_budget=category, budget_plan=next_month_plan)
            if monthly_amount is None
            else ExpenseConfigChange(
                budget=ExpenseBudget(category=category, amount=monthly_amount),
                budget_plan=next_month_plan,
            )
        )
        config = await ucs.update_expense_analysis.execute(change)
        return {"budgets": config.planBudgets if next_month_plan else config.budgets}
