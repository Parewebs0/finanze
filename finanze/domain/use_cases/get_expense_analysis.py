import abc

from domain.expense_analysis import ExpenseAnalysis, ExpenseAnalysisQuery


class GetExpenseAnalysis(metaclass=abc.ABCMeta):
    @abc.abstractmethod
    async def execute(self, query: ExpenseAnalysisQuery) -> ExpenseAnalysis:
        raise NotImplementedError
