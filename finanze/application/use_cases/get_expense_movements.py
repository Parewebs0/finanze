from datetime import timedelta

from application.use_cases.expense_movements_loader import ExpenseMovementsLoader
from domain.expense_analysis import (
    MONTH_SHIFT_MAX_DAYS,
    ExpenseMovement,
    ExpenseMovementsQuery,
    in_range,
)
from domain.labeling import normalize_text
from domain.use_cases.get_expense_movements import GetExpenseMovements


class GetExpenseMovementsImpl(GetExpenseMovements):
    def __init__(self, loader: ExpenseMovementsLoader):
        self._loader = loader

    async def execute(self, query: ExpenseMovementsQuery) -> list[ExpenseMovement]:
        movements, _, _ = await self._loader.load(
            query,
            query.from_date - timedelta(days=MONTH_SHIFT_MAX_DAYS),
            query.to_date,
        )
        search = normalize_text(query.search) if query.search else None
        return [
            movement
            for movement in in_range(movements, query.from_date, query.to_date)
            if (query.include_excluded or not movement.excluded)
            and (not query.categories or movement.category in query.categories)
            and (not search or search in normalize_text(movement.concept))
        ]
