from typing import Any

from domain.available_sources import FinancialEntityStatus
from domain.entity import EntityOrigin, EntityType, Feature
from domain.entity_login import LoginOptions
from domain.exception.exceptions import ExecutionConflict, TooManyRequests
from domain.external_entity import ExternalFetchRequest
from domain.fetch_result import FetchOptions, FetchRequest, FetchResult, FetchResultCode

from infrastructure.mcp.registry import ToolRegistry
from infrastructure.mcp.tools.common import EntityIds
from infrastructure.mcp.tools.fetch import fetch_response
from infrastructure.mcp.use_cases import McpUseCases

_FEATURES = [Feature.POSITION, Feature.TRANSACTIONS]


def register(registry: ToolRegistry, ucs: McpUseCases):
    async def refresh(source) -> list[dict[str, Any]]:
        if source.external_entity_id:
            result = await ucs.fetch_external_financial_data.execute(
                ExternalFetchRequest(source.external_entity_id, _FEATURES)
            )
            return [fetch_response(result)]
        results = []
        for account in source.accounts or []:
            result = await ucs.fetch_financial_data.execute(
                FetchRequest(
                    entity_account_id=account.id,
                    features=[f for f in _FEATURES if f in source.features],
                    fetch_options=FetchOptions(),
                    # Never sends a code to the phone of the user
                    login_options=LoginOptions(avoid_new_login=True),
                )
            )
            results.append(fetch_response(result))
        return results

    # Together with the spending changes and not with the connections, so it can
    # be allowed without letting a client connect or disconnect providers
    @registry.write(
        "Refresh bank data",
        category="activity_labels",
        idempotent=True,
        open_world=True,
    )
    async def refresh_bank_data(entities: EntityIds = None):
        """Bring the latest balances and movements of the connected banks and brokers, without asking the user for codes. Call it before an analysis when last_fetch in list_entities is older than a day, not more often: banks allow few updates a day, and COOLDOWN means the data is already recent. When an entity needs the user (expired link or session), next_step says what to ask."""
        chosen = set(entities or [])
        response = []
        for source in (await ucs.get_available_entities.execute()).entities:
            if (
                source.type != EntityType.FINANCIAL_INSTITUTION
                or source.origin == EntityOrigin.MANUAL
                or source.status == FinancialEntityStatus.DISCONNECTED
                or (chosen and source.id not in chosen)
            ):
                continue
            try:
                results = await refresh(source)
            # One bank failing must not stop the rest
            except (TooManyRequests, ExecutionConflict) as error:
                code = (
                    FetchResultCode.COOLDOWN
                    if isinstance(error, TooManyRequests)
                    else FetchResultCode.CURRENTLY_UNAVAILABLE
                )
                results = [fetch_response(FetchResult(code))]
            response.extend({"entity": source.name, **r} for r in results)
        return {"results": response}
