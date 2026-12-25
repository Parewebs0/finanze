from dataclasses import replace
from typing import Annotated, Iterable, Optional

from domain.auto_contributions import ContributionQueryRequest
from domain.dezimal import Dezimal
from domain.gains_timeline import (
    GainsAssetFilter,
    GainsMetrics,
    GainsTimelinePoint,
    GainsTimelineQuery,
)
from domain.global_position import PositionQueryRequest, ProductType
from domain.historic import HistoricQueryRequest, HistoricSortBy, SortOrder
from domain.networth_summary import NetworthSummaryQuery
from domain.networth_timeline import NetworthTimelineQuery
from pydantic import Field

from infrastructure.mcp.registry import ToolRegistry
from infrastructure.mcp.tools.common import (
    CurrencyCode,
    EntityIds,
    FromDate,
    Granularity,
    Page,
    PointsGranularity,
    ProductTypes,
    ToDate,
    group_by_period,
    resolve_currency,
    sample,
)
from infrastructure.mcp.use_cases import McpUseCases

RealFilter = Annotated[
    Optional[bool],
    Field(
        description="true: only data fetched from entities, false: only manually added or imported data. Omit for both."
    ),
]


def _compound_period_return(
    last: GainsMetrics, period: Iterable[Optional[GainsMetrics]]
) -> GainsMetrics:
    returns = [
        metrics.period_return
        for metrics in period
        if metrics is not None and metrics.period_return is not None
    ]
    if not returns:
        return last
    growth = Dezimal(1)
    for period_return in returns:
        growth *= 1 + period_return
    return replace(last, period_return=growth - 1)


def sample_gains(
    points: list[GainsTimelinePoint], granularity: Granularity
) -> list[GainsTimelinePoint]:
    """Keeps the last point of each period, with the return of the whole period.

    The timeline is daily, so the return of the last day alone says nothing about
    the period, and it is zero whenever that day is not a trading one.
    """
    if granularity == Granularity.DAY:
        return points
    return [
        replace(
            period[-1],
            metrics=_compound_period_return(
                period[-1].metrics, (point.metrics for point in period)
            ),
            breakdown={
                key: _compound_period_return(
                    metrics, (point.breakdown.get(key) for point in period)
                )
                for key, metrics in period[-1].breakdown.items()
            },
        )
        for period in group_by_period(points, granularity, lambda p: p.date)
    ]


def register(registry: ToolRegistry, ucs: McpUseCases):
    @registry.read("Get net worth", category="positions")
    async def get_net_worth(currency: CurrencyCode = None):
        """Get the current total net worth and its breakdown by asset bucket (product types, plus REAL_ESTATE and REAL_ESTATE_RESIDENCE), converted to one currency. Loans and credits are subtracted."""
        base_currency = await resolve_currency(ucs, currency)
        return await ucs.get_networth_summary.execute(
            NetworthSummaryQuery(base_currency=base_currency)
        )

    @registry.read("Get positions", category="positions")
    async def get_positions(
        entities: EntityIds = None,
        product_types: ProductTypes = None,
        real: RealFilter = None,
    ):
        """Get the detailed current positions (accounts, cards, loans, stocks/ETFs, funds, deposits, crypto, commodities, etc.) grouped by entity ID, in their original currencies."""
        return await ucs.get_position.execute(
            PositionQueryRequest(entities=entities, products=product_types, real=real)
        )

    @registry.read("Get periodic contributions", category="budget")
    async def get_contributions(entities: EntityIds = None, real: RealFilter = None):
        """Get the periodic automatic contributions (recurring investment orders, e.g. monthly fund or ETF purchases) grouped by entity ID."""
        return await ucs.get_contributions.execute(
            ContributionQueryRequest(entities=entities, real=real)
        )

    @registry.read("Get historic positions", category="positions")
    async def get_historic_positions(
        entities: EntityIds = None,
        product_types: ProductTypes = None,
        page: Page = 1,
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
        sort_by: HistoricSortBy = HistoricSortBy.MATURITY,
        sort_order: SortOrder = SortOrder.DESC,
    ):
        """Get past completed Real Estate Crowdfunding and Factoring investments with invested amounts, returns, and related transactions."""
        return await ucs.get_historic.execute(
            HistoricQueryRequest(
                entities=entities,
                product_types=product_types,
                page=page,
                limit=limit,
                sort_by=sort_by,
                sort_order=sort_order,
            )
        )

    @registry.read("Get net worth timeline", category="positions")
    async def get_net_worth_timeline(
        currency: CurrencyCode = None,
        from_date: FromDate = None,
        to_date: ToDate = None,
        granularity: PointsGranularity = Granularity.MONTH,
    ):
        """Get the historical net worth evolution, with total and breakdown by asset bucket per point."""
        base_currency = await resolve_currency(ucs, currency)
        timeline = await ucs.get_networth_timeline.execute(
            NetworthTimelineQuery(
                base_currency=base_currency, from_date=from_date, to_date=to_date
            )
        )
        return {
            "currency": timeline.currency,
            "points": sample(timeline.points, granularity, lambda p: p.date),
        }

    @registry.read("Get gains timeline", category="positions")
    async def get_gains_timeline(
        product_types: Annotated[
            list[ProductType],
            Field(
                description="Investment product types to analyze, e.g. STOCK_ETF, FUND, CRYPTO.",
                min_length=1,
            ),
        ],
        currency: CurrencyCode = None,
        entities: EntityIds = None,
        from_date: FromDate = None,
        to_date: ToDate = None,
        granularity: PointsGranularity = Granularity.MONTH,
        include_breakdown: Annotated[
            bool, Field(description="Include per asset metrics in each point.")
        ] = False,
    ):
        """Get investment performance over time: value, cost basis, net contributions, gain, period return and index per point, plus XIRR and data quality warnings.

        value, cost_basis, net_contributions, gain and index are as of the point date; period_return is the time-weighted return of the whole sampled period (as a fraction, net of contributions), not of its last day. gain is value minus net_contributions, and also minus opening_value when from_date is set.
        cost_basis and net_contributions are not meant to match. cost_basis is the acquisition cost of what is held now, as reported by the entity when available. net_contributions is the money put in minus the money taken out: a sale takes out its full proceeds, so realized gains lower it, as dividends do, while fees raise it. Fund transfers (SWITCH_FROM/SWITCH_TO, TRANSFER_OUT/TRANSFER_IN) leave net_contributions unchanged once both legs settle, but cost_basis moves if the entity restates the cost of the target fund at its market value.
        Money travelling between two funds stays in value, at the amount that left. The FUNDS_IN_TRANSIT warning is present while the last point includes it. An outgoing transfer without its arriving side is assumed to be on its way for 14 days, and counts as a withdrawal after that.
        PARTIAL_COST_BASIS means a transfer came from a fund without known purchases: its money counts as contributed when it arrived, so earlier gains are missing."""
        base_currency = await resolve_currency(ucs, currency)
        timeline = await ucs.get_gains_timeline.execute(
            GainsTimelineQuery(
                assets=[GainsAssetFilter(product_type=p) for p in product_types],
                base_currency=base_currency,
                entities=entities,
                from_date=from_date,
                to_date=to_date,
            )
        )
        points = sample_gains(timeline.points, granularity)
        if not include_breakdown:
            points = [
                {"date": p.date, "metrics": p.metrics, "estimated": p.estimated}
                for p in points
            ]
        return {
            "currency": timeline.currency,
            "method": timeline.method,
            "basis": timeline.basis,
            "quality": timeline.quality,
            "basis_status": timeline.basis_status,
            "xirr": timeline.xirr,
            "annualized_xirr": timeline.annualized_xirr,
            "opening_value": timeline.opening_value,
            "warnings": timeline.warnings,
            "not_applicable_reasons": timeline.not_applicable_reasons,
            "points": points,
        }
