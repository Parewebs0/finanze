import abc

from domain.expense_analysis import ExpenseConfigChange
from domain.settings import ExpenseAnalysisConfig


class UpdateExpenseAnalysis(metaclass=abc.ABCMeta):
    @abc.abstractmethod
    async def execute(self, change: ExpenseConfigChange) -> ExpenseAnalysisConfig:
        raise NotImplementedError
