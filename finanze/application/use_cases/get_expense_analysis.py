from datetime import datetime

from application.use_cases.expense_movements_loader import ExpenseMovementsLoader
from dateutil.tz import tzlocal
from domain.expense_analysis import (
    ExpenseAnalysis,
    ExpenseAnalysisQuery,
    analysis_window,
    analyze,
)
from domain.use_cases.get_expense_analysis import GetExpenseAnalysis


class GetExpenseAnalysisImpl(GetExpenseAnalysis):
    def __init__(self, loader: ExpenseMovementsLoader):
        self._loader = loader

    async def execute(self, query: ExpenseAnalysisQuery) -> ExpenseAnalysis:
        today = datetime.now(tzlocal()).date()
        window_from, window_to = analysis_window(query.from_date, query.to_date, today)
        movements, config, internal_transfers = await self._loader.load(
            query, window_from, window_to
        )
        return analyze(movements, config, query, today, internal_transfers)
