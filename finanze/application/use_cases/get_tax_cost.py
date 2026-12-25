from datetime import datetime

from application.ports.entity_port import EntityPort
from application.ports.position_port import PositionPort
from application.ports.transaction_port import TransactionPort
from dateutil.tz import tzlocal
from domain.global_position import FundType, PositionQueryRequest, ProductType
from domain.tax_cost.lots import Holding, TaxCostReport, build_tax_cost
from domain.use_cases.get_tax_cost import GetTaxCost, TaxCostQuery

_PRODUCTS = [ProductType.FUND, ProductType.STOCK_ETF]


class GetTaxCostImpl(GetTaxCost):
    def __init__(
        self,
        position_port: PositionPort,
        transaction_port: TransactionPort,
        entity_port: EntityPort,
    ):
        self._position_port = position_port
        self._transaction_port = transaction_port
        self._entity_port = entity_port

    async def execute(self, query: TaxCostQuery) -> TaxCostReport:
        disabled = [e.id for e in await self._entity_port.get_disabled_entities()]
        txs = await self._transaction_port.get_all(
            excluded_entities=disabled, product_types=_PRODUCTS
        )
        by_entity = await self._position_port.get_last_by_entity_broken_down(
            PositionQueryRequest(excluded_entities=disabled, products=_PRODUCTS)
        )
        holdings = [
            Holding(
                isin=entry.isin,
                name=entry.name,
                product_type=product,
                units=entry.shares,
                market_value=entry.market_value,
                currency=entry.currency,
                entity_id=entity.id,
            )
            for entity, positions in by_entity.items()
            for position in positions
            for product in _PRODUCTS
            if product in position.products
            for entry in position.products[product].entries
            # Pension plans have no capital gains to compute
            if entry.type != FundType.PENSION_FUND
        ]
        report = build_tax_cost(
            txs.investment or [], holdings, datetime.now(tzlocal()).date()
        )
        # Filtered at the end: FIFO needs what is held everywhere
        if query.entities:
            chosen = set(query.entities)
            report = TaxCostReport(
                positions=[
                    p for p in report.positions if chosen.intersection(p.entity_ids)
                ],
                unsettled_switches=[
                    s for s in report.unsettled_switches if s.entity_id in chosen
                ],
            )
        return report
