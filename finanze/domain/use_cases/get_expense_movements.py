import abc

from domain.expense_analysis import ExpenseMovement, ExpenseMovementsQuery


class GetExpenseMovements(metaclass=abc.ABCMeta):
    @abc.abstractmethod
    async def execute(self, query: ExpenseMovementsQuery) -> list[ExpenseMovement]:
        raise NotImplementedError
