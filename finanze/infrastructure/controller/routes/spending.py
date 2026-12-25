from dataclasses import asdict
from datetime import date, datetime
from typing import Callable
from uuid import UUID

from dateutil.tz import tzlocal
from domain.exception.exceptions import TransactionNotFound
from domain.spending.analysis import SpendingQuery
from domain.spending.changes import SpendingChange
from domain.spending.ledger import Movement
from domain.use_cases.spending import Spending
from pydantic import ValidationError
from quart import jsonify, request

MAX_RANGE_DAYS = 3660
MAX_MONTHS = 60


def _invalid(message: str):
    return jsonify({"code": "INVALID_REQUEST", "message": message}), 400


def movement_body(movement: Movement) -> dict:
    return {**asdict(movement), "group": movement.group, "party": movement.party}


def _query() -> SpendingQuery:
    args = request.args
    today = datetime.now(tzlocal()).date()
    query = SpendingQuery(
        currency=(args.get("currency") or "EUR").upper(),
        from_date=date.fromisoformat(
            args.get("from_date") or today.replace(day=1).isoformat()
        ),
        to_date=date.fromisoformat(args.get("to_date") or today.isoformat()),
        entities=[UUID(e) for e in args.getlist("entity")] or None,
        category=args.get("category") or None,
        business={"true": True, "false": False}.get(args.get("business", "")),
    )
    if query.from_date > query.to_date:
        raise ValueError("from_date must be before or equal to to_date")
    if (query.to_date - query.from_date).days > MAX_RANGE_DAYS:
        raise ValueError("Date range is too large")
    return query


def _validated(handler: Callable) -> Callable:
    async def wrapper(service: Spending):
        try:
            return jsonify(await handler(service)), 200
        except (ValidationError, ValueError) as e:
            return _invalid(str(e))
        except TransactionNotFound as e:
            return jsonify({"code": "TX_NOT_FOUND", "message": str(e)}), 404

    return wrapper


@_validated
async def spending_analysis(service: Spending):
    return await service.analyze(_query())


@_validated
async def spending_movements(service: Spending):
    return {"movements": [movement_body(m) for m in await service.movements(_query())]}


@_validated
async def spending_trends(service: Spending):
    months = min(MAX_MONTHS, max(1, int(request.args.get("months", 12))))
    return {"months": await service.trends(_query(), months)}


@_validated
async def spending_insights(service: Spending):
    return await service.insights(_query().currency)


@_validated
async def spending_review(service: Spending):
    result = await service.review(_query())
    return {
        "merchants": result.merchants,
        "suggestions": [
            {
                "match": s.match,
                "inflow": movement_body(s.inflow),
                "expense": movement_body(s.expense),
            }
            for s in result.suggestions
        ],
        "unmatched_received": [movement_body(m) for m in result.unmatched_received],
        "unclear": [movement_body(m) for m in result.unclear],
    }


@_validated
async def spending_business(service: Spending):
    query = _query()
    result = await service.business(query.currency, query.from_date, query.to_date)
    return {
        **asdict(result),
        "movements": [movement_body(m) for m in result.movements],
        "candidates": [movement_body(m) for m in result.candidates],
    }


@_validated
async def financial_overview(service: Spending):
    return await service.overview(_query().currency)


@_validated
async def spending_config(service: Spending):
    return await service.config()


@_validated
async def update_spending(service: Spending):
    body = await request.get_json()
    if not isinstance(body, dict) or not body:
        raise ValueError("Expected an object with changes")
    unknown = set(body) - set(SpendingChange.__dataclass_fields__)
    if unknown:
        raise ValueError(f"Unknown changes: {', '.join(sorted(unknown))}")
    return await service.update(SpendingChange(**body))
