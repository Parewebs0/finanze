import abc
from datetime import date
from typing import Optional

from domain.settings import ExpenseAnalysisConfig
from domain.spending.analysis import (
    BusinessSummary,
    MonthPoint,
    SpendingAnalysis,
    SpendingQuery,
    SpendingReview,
)
from domain.spending.changes import SpendingChange
from domain.spending.insights import FinancialOverview, SpendingInsights
from domain.spending.ledger import Movement


class Spending(metaclass=abc.ABCMeta):
    """Single source of every spending figure, for the app and for MCP."""

    @abc.abstractmethod
    async def analyze(self, query: SpendingQuery) -> SpendingAnalysis:
        raise NotImplementedError

    @abc.abstractmethod
    async def movements(self, query: SpendingQuery) -> list[Movement]:
        raise NotImplementedError

    @abc.abstractmethod
    async def trends(self, query: SpendingQuery, months: int) -> list[MonthPoint]:
        raise NotImplementedError

    @abc.abstractmethod
    async def insights(self, currency: str) -> SpendingInsights:
        raise NotImplementedError

    @abc.abstractmethod
    async def review(self, query: SpendingQuery) -> SpendingReview:
        raise NotImplementedError

    @abc.abstractmethod
    async def business(
        self, currency: str, from_date: date, to_date: date
    ) -> BusinessSummary:
        raise NotImplementedError

    @abc.abstractmethod
    async def overview(self, currency: str) -> FinancialOverview:
        raise NotImplementedError

    @abc.abstractmethod
    async def config(self) -> ExpenseAnalysisConfig:
        raise NotImplementedError

    @abc.abstractmethod
    async def update(
        self, change: SpendingChange, today: Optional[date] = None
    ) -> ExpenseAnalysisConfig:
        raise NotImplementedError
