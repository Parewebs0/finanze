import abc
from dataclasses import dataclass
from typing import Optional
from uuid import UUID

from domain.tax_cost.lots import TaxCostReport


@dataclass(frozen=True)
class TaxCostQuery:
    entities: Optional[list[UUID]] = None


class GetTaxCost(metaclass=abc.ABCMeta):
    @abc.abstractmethod
    async def execute(self, query: TaxCostQuery) -> TaxCostReport:
        raise NotImplementedError
