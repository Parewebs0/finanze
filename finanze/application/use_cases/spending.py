from asyncio import Lock
from dataclasses import replace
from datetime import date, datetime
from typing import Optional

from application.ports.config_port import ConfigPort
from application.ports.entity_port import EntityPort
from application.ports.exchange_rate_storage import ExchangeRateStorage
from application.ports.external_entity_port import ExternalEntityPort
from application.ports.label_port import LabelPort
from application.ports.last_fetches_port import LastFetchesPort
from application.ports.pending_flow_port import PendingFlowPort
from application.ports.transaction_port import TransactionPort
from dateutil.tz import tzlocal
from domain.cashflow import CASHFLOW_TX_TYPES, rate_converter
from domain.earnings_expenses import FlowStatus, FlowType
from domain.external_entity import ExternalEntityStatus
from domain.global_position import ProductType
from domain.networth_summary import NetworthSummaryQuery
from domain.settings import ExpenseAnalysisConfig, PartialSettings, SettingsSection
from domain.spending.analysis import (
    BusinessSummary,
    MonthPoint,
    SpendingAnalysis,
    SpendingQuery,
    SpendingReview,
    analyze,
    business_summary,
    counted,
    in_range,
    monthly_points,
    review,
)
from domain.spending.changes import SpendingChange, apply_change
from domain.spending.insights import (
    ConnectionStatus,
    FinancialOverview,
    PlannedPayment,
    SpendingInsights,
    build_overview,
    find_insights,
)
from domain.spending.ledger import Ledger, Movement, Purchase, build_ledger, round2
from domain.transactions import AccountTxSelection, TxType
from domain.use_cases.get_networth_summary import GetNetworthSummary
from domain.use_cases.spending import Spending


def _today() -> date:
    return datetime.now(tzlocal()).date()


class SpendingService(Spending):
    def __init__(
        self,
        transaction_port: TransactionPort,
        entity_port: EntityPort,
        label_port: LabelPort,
        exchange_rate_storage: ExchangeRateStorage,
        config_port: ConfigPort,
        external_entity_port: ExternalEntityPort,
        last_fetches_port: LastFetchesPort,
        get_networth_summary: GetNetworthSummary,
        pending_flow_port: PendingFlowPort,
    ):
        self._transaction_port = transaction_port
        self._entity_port = entity_port
        self._label_port = label_port
        self._exchange_rate_storage = exchange_rate_storage
        self._config_port = config_port
        self._external_entity_port = external_entity_port
        self._last_fetches_port = last_fetches_port
        self._get_networth_summary = get_networth_summary
        self._pending_flow_port = pending_flow_port
        self._lock = Lock()

    async def config(self) -> ExpenseAnalysisConfig:
        settings = await self._config_port.load_sections(
            {SettingsSection.EXPENSE_ANALYSIS}
        )
        return settings.expenseAnalysis or ExpenseAnalysisConfig()

    async def _ledger(
        self, currency: str, entities: Optional[list] = None
    ) -> tuple[Ledger, ExpenseAnalysisConfig]:
        config = await self.config()
        disabled = {e.id for e in await self._entity_port.get_disabled_entities()}
        # Names, employers and transfers are learned from every account, even
        # when only some of them are shown
        txs = await self._transaction_port.get_account_txs(
            AccountTxSelection(types=CASHFLOW_TX_TYPES)
        )
        labels = {
            label.id: label.key
            for label in await self._label_port.get_all()
            if label.id and label.key
        }
        convert = rate_converter(await self._exchange_rate_storage.get(), currency)
        ledger = build_ledger(
            [tx for tx in txs if tx.entity.id not in disabled],
            config,
            convert,
            currency,
            labels,
            await self._purchases(txs, disabled, convert),
        )
        if entities:
            chosen = set(entities)
            shown = [m for m in ledger.movements if m.entity_id in chosen]
            ids = {m.id for m in shown}
            ledger = replace(
                ledger,
                movements=shown,
                suggestions=[
                    s
                    for s in ledger.suggestions
                    if s.inflow_id in ids and s.expense_id in ids
                ],
            )
        return ledger, config

    async def _purchases(self, txs, disabled: set, convert) -> list[Purchase]:
        """Investments whose payment is not in any account."""
        if not txs:
            return []
        paid = {tx.linked_tx for tx in txs if tx.linked_tx}
        bought = await self._transaction_port.get_investment_txs_in_range(
            None, min(tx.date for tx in txs).date(), _today()
        )
        result = []
        for tx in bought:
            if (
                tx.type not in (TxType.BUY, TxType.INVESTMENT)
                or tx.ref in paid
                or tx.entity.id in disabled
            ):
                continue
            amount = convert(abs(tx.amount), tx.currency)
            if amount is not None:
                day = getattr(tx, "order_date", None) or tx.date
                result.append(Purchase(date=day.date(), amount=float(amount)))
        return result

    async def _planned(self, currency: str) -> list[PlannedPayment]:
        convert = rate_converter(await self._exchange_rate_storage.get(), currency)
        result = []
        for flow in await self._pending_flow_port.get_all():
            if flow.flow_type != FlowType.EXPENSE or flow.status != FlowStatus.ACTIVE:
                continue
            amount = convert(abs(flow.amount), flow.currency)
            if amount is not None:
                result.append(
                    PlannedPayment(flow.name, round2(float(amount)), flow.date)
                )
        return sorted(result, key=lambda p: p.day or date.max)

    async def analyze(self, query: SpendingQuery) -> SpendingAnalysis:
        ledger, config = await self._ledger(query.currency, query.entities)
        return analyze(ledger, config, query, _today())

    async def movements(self, query: SpendingQuery) -> list[Movement]:
        ledger, _ = await self._ledger(query.currency, query.entities)
        return [
            m
            for m in in_range(ledger.movements, query.from_date, query.to_date)
            if (query.category is None or m.category == query.category)
            and (query.business is None or m.business == query.business)
        ]

    async def trends(self, query: SpendingQuery, months: int) -> list[MonthPoint]:
        ledger, _ = await self._ledger(query.currency, query.entities)
        return monthly_points(counted(ledger, query.business), query.to_date, months)

    async def insights(self, currency: str) -> SpendingInsights:
        ledger, config = await self._ledger(currency)
        return find_insights(ledger, config, currency, _today())

    async def review(self, query: SpendingQuery) -> SpendingReview:
        ledger, _ = await self._ledger(query.currency, query.entities)
        return review(ledger, query.from_date, query.to_date)

    async def business(
        self, currency: str, from_date: date, to_date: date
    ) -> BusinessSummary:
        ledger, _ = await self._ledger(currency)
        return business_summary(ledger, currency, from_date, to_date)

    async def overview(self, currency: str) -> FinancialOverview:
        today = _today()
        ledger, config = await self._ledger(currency)
        summary = await self._get_networth_summary.execute(
            NetworthSummaryQuery(base_currency=currency)
        )
        breakdown = {k: float(v) for k, v in summary.breakdown.items() if v}
        return build_overview(
            ledger,
            config,
            currency,
            today,
            net_worth=float(summary.total),
            breakdown=breakdown,
            account_cash=breakdown.get(ProductType.ACCOUNT.value, 0.0),
            connections=await self._connections(today),
            planned=await self._planned(currency),
        )

    async def _connections(self, today: date) -> list[ConnectionStatus]:
        result = []
        for external in await self._external_entity_port.get_all():
            if external.status != ExternalEntityStatus.LINKED:
                continue
            entity = await self._entity_port.get_by_id(external.entity_id)
            if entity is None:
                continue
            expires = _parse_day((external.payload or {}).get("valid_until"))
            fetches = await self._last_fetches_port.get_by_entity_id(entity.id)
            result.append(
                ConnectionStatus(
                    entity=entity.name,
                    consent_expires=expires,
                    days_left=(expires - today).days if expires else None,
                    last_update=max((f.date.date() for f in fetches), default=None),
                )
            )
        return result

    async def update(
        self, change: SpendingChange, today: Optional[date] = None
    ) -> ExpenseAnalysisConfig:
        async with self._lock:
            settings = await self._config_port.load_sections({SettingsSection.GENERAL})
            ledger, config = await self._ledger(settings.general.defaultCurrency)
            config = apply_change(config, change, ledger, today or _today())
            await self._config_port.save(PartialSettings(expenseAnalysis=config))
            return config


def _parse_day(value) -> Optional[date]:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None
