import json
from datetime import date

import pytest

from domain.dezimal import Dezimal
from domain.gains_timeline import GainsMetrics, GainsTimeline, GainsTimelinePoint

SATURDAY_MONTH_END = date(2024, 8, 31)


def _point(day, value, period_return, fund_return=None):
    def metrics(daily_return):
        return GainsMetrics(
            value=Dezimal(value),
            cost_basis=Dezimal(1000),
            net_contributions=Dezimal(1000),
            gain=Dezimal(value) - 1000,
            period_return=Dezimal(daily_return),
            index=Dezimal(100),
        )

    return GainsTimelinePoint(
        date=day,
        metrics=metrics(period_return),
        breakdown={"FUND": metrics(fund_return)} if fund_return is not None else {},
    )


async def _call(mcp_env, points, **arguments):
    mcp_env.ucs.get_gains_timeline.execute.return_value = GainsTimeline(
        currency="EUR", points=points
    )
    token = (await mcp_env.configure(enabled=True, read_only=True))["token"]
    async with mcp_env.connect(token) as client:
        result = await client.call_tool(
            "get_gains_timeline",
            {"product_types": ["FUND"], "currency": "EUR", **arguments},
        )
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)["points"]


def _points():
    return [
        _point(date(2024, 7, 30), "1000", "0", "0"),
        _point(date(2024, 7, 31), "1100", "0.1", "0.2"),
        _point(date(2024, 8, 29), "1210", "0.1", "0.5"),
        _point(date(2024, 8, 30), "1452", "0.2", "0"),
        # nothing trades on a weekend, so the last daily return is zero
        _point(SATURDAY_MONTH_END, "1452", "0", "0"),
    ]


@pytest.mark.asyncio
async def test_monthly_period_return_covers_the_whole_month(mcp_env):
    points = await _call(mcp_env, _points(), include_breakdown=True)

    assert [point["date"] for point in points] == ["2024-07-31", "2024-08-31"]
    assert [point["metrics"]["period_return"] for point in points] == [
        pytest.approx(0.1),
        pytest.approx(0.32),
    ]
    assert [point["breakdown"]["FUND"]["period_return"] for point in points] == [
        pytest.approx(0.2),
        pytest.approx(0.5),
    ]
    assert points[-1]["metrics"]["value"] == 1452


@pytest.mark.asyncio
async def test_weekly_period_return_covers_the_whole_week(mcp_env):
    points = await _call(mcp_env, _points(), granularity="WEEK")

    assert points[-1]["metrics"]["period_return"] == pytest.approx(0.32)


@pytest.mark.asyncio
async def test_daily_period_return_is_left_as_is(mcp_env):
    points = await _call(mcp_env, _points(), granularity="DAY")

    assert [point["metrics"]["period_return"] for point in points] == [
        0,
        0.1,
        0.1,
        0.2,
        0,
    ]
