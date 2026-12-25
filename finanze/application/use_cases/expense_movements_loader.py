from datetime import date

from application.ports.config_port import ConfigPort
from application.ports.entity_port import EntityPort
from application.ports.exchange_rate_storage import ExchangeRateStorage
from application.ports.transaction_port import TransactionPort
from domain.cashflow import CASHFLOW_TX_TYPES, rate_converter
from domain.expense_analysis import (
    ExpenseAnalysisQuery,
    ExpenseMovement,
    build_movements,
    drop_internal_transfers,
)
from domain.settings import ExpenseAnalysisConfig, SettingsSection
from domain.transactions import AccountTxSelection


class ExpenseMovementsLoader:
    def __init__(
        self,
        transaction_port: TransactionPort,
        entity_port: EntityPort,
        exchange_rate_storage: ExchangeRateStorage,
        config_port: ConfigPort,
    ):
        self._transaction_port = transaction_port
        self._entity_port = entity_port
        self._exchange_rate_storage = exchange_rate_storage
        self._config_port = config_port

    async def load(
        self, query: ExpenseAnalysisQuery, from_date: date, to_date: date
    ) -> tuple[list[ExpenseMovement], ExpenseAnalysisConfig, int]:
        settings = await self._config_port.load_sections(
            {SettingsSection.EXPENSE_ANALYSIS}
        )
        config = settings.expenseAnalysis or ExpenseAnalysisConfig()
        disabled = {e.id for e in await self._entity_port.get_disabled_entities()}
        txs = await self._transaction_port.get_account_txs(
            AccountTxSelection(
                from_date=from_date,
                to_date=to_date,
                entities=query.entities,
                types=CASHFLOW_TX_TYPES,
            )
        )
        txs = [tx for tx in txs if tx.entity.id not in disabled]
        txs, internal_transfers = drop_internal_transfers(txs)
        convert = rate_converter(
            await self._exchange_rate_storage.get(), query.currency
        )
        movements = build_movements(txs, config, convert, query.currency)
        return movements, config, internal_transfers
