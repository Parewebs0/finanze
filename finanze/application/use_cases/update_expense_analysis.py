from asyncio import Lock
from uuid import UUID

from application.ports.config_port import ConfigPort
from application.ports.transaction_port import TransactionPort
from domain.exception.exceptions import TransactionNotFound
from domain.expense_analysis import (
    SPLIT_SEPARATOR,
    ExpenseConfigChange,
    apply_change,
    is_inflow,
)
from domain.settings import ExpenseAnalysisConfig, PartialSettings, SettingsSection
from domain.transactions import AccountTx, AccountTxSelection
from domain.use_cases.update_expense_analysis import UpdateExpenseAnalysis


class UpdateExpenseAnalysisImpl(UpdateExpenseAnalysis):
    def __init__(self, config_port: ConfigPort, transaction_port: TransactionPort):
        self._config_port = config_port
        self._transaction_port = transaction_port
        self._lock = Lock()

    async def execute(self, change: ExpenseConfigChange) -> ExpenseAnalysisConfig:
        await self._validate_movements(change)
        async with self._lock:
            settings = await self._config_port.load_sections(
                {SettingsSection.EXPENSE_ANALYSIS}
            )
            config = apply_change(
                settings.expenseAnalysis or ExpenseAnalysisConfig(), change
            )
            await self._config_port.save(PartialSettings(expenseAnalysis=config))
            return config

    async def _validate_movements(self, change: ExpenseConfigChange) -> None:
        outflow_ids = [c.movement_id for c in change.categorize]
        if change.split_id:
            outflow_ids.append(change.split_id)
        txs = await self._get_txs([*outflow_ids, *change.exclude])
        for movement_id in outflow_ids:
            if is_inflow(txs[_tx_id(movement_id)]):
                raise ValueError(
                    f"{movement_id} is income, only expenses have an editable category"
                )
        if change.split_id and change.split_parts:
            total = float(abs(txs[_tx_id(change.split_id)].amount))
            if sum(part.amount for part in change.split_parts) > total + 0.01:
                raise ValueError(f"The parts exceed the movement amount ({total})")

    async def _get_txs(self, movement_ids: list[str]) -> dict[str, AccountTx]:
        ids = {_tx_id(movement_id) for movement_id in movement_ids}
        if not ids:
            return {}
        found = {
            str(tx.id): tx
            for tx in await self._transaction_port.get_account_txs(
                AccountTxSelection(ids=[UUID(tx_id) for tx_id in ids])
            )
        }
        missing = ids - set(found)
        if missing:
            raise TransactionNotFound(", ".join(sorted(missing)))
        return found


def _tx_id(movement_id: str) -> str:
    return movement_id.split(SPLIT_SEPARATOR, 1)[0].lower()
