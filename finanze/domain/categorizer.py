from enum import Enum
from typing import Optional

from domain.spending.categories import CATEGORY_CRITERIA as SPENDING_CRITERIA
from domain.spending.categories import OUTFLOW_CATEGORIES
from pydantic.dataclasses import dataclass


class CategorizerProvider(str, Enum):
    OPENROUTER = "openrouter"
    DIRECT = "direct"


@dataclass
class CategorizerConnection:
    provider: CategorizerProvider
    api_key: str


@dataclass
class CategorizerStatus:
    connected: bool
    provider: Optional[CategorizerProvider] = None
    key_hint: Optional[str] = None


@dataclass
class CategorizerPayment:
    id: str
    concept: str
    amount: float
    currency: str = "EUR"
    date: str = ""
    entity_name: str = ""


@dataclass
class CategorizerAssignment:
    id: str
    category: str
    confidence: Optional[float] = None


HOUSEHOLD_CONTEXT = {
    "locale": "es-ES",
    "country": "Spain",
    "kind": "personal household banking",
    "notes": (
        "Movements come from Spanish banks (Santander and others). "
        "Concepts are short, often uppercase and abbreviated. "
        "NÓMINA / ABONO NOMINA / SALARIO on an inflow is the monthly paycheck. "
        "Spanish employers often pay that paycheck on the last business days "
        "of the previous month. Bizum RECIBIDO is money received from a person; "
        "Bizum ENVIADO is money sent. Incoming transfers (TRANSFER_IN, "
        "positive amount) are always income. ownTransfer is outflow only."
    ),
}


# Jev only classifies money going out
CATEGORY_CRITERIA: dict[str, str] = {
    category: f"Outflow only. {SPENDING_CRITERIA[category]}"
    for category in OUTFLOW_CATEGORIES
}

CATEGORY_IDS = frozenset(CATEGORY_CRITERIA)
