from dataclasses import field, replace
from datetime import date
from typing import Optional
from uuid import uuid4

from domain.exception.exceptions import TransactionNotFound
from domain.settings import (
    ExpenseAnalysisConfig,
    ExpenseBudget,
    ExpenseCategoryOverride,
    ExpenseMatch,
    ExpenseMerchantRule,
    ExpenseSavingsPocket,
    ExpenseSplitPart,
    ExpenseTxSplit,
)
from domain.spending.categories import (
    ALL_CATEGORIES,
    CONSUMPTION_CATEGORIES,
    INCOME_CATEGORIES,
    INFLOW_CATEGORIES,
    OUTFLOW_CATEGORIES,
)
from domain.spending.concept import merchant_key
from domain.spending.ledger import Ledger, Movement, round2, split_parent_id
from pydantic.dataclasses import dataclass


@dataclass
class CategoryAssignment:
    movement_id: str
    category: str
    # Remember it for the same merchant. By default it is remembered for shops
    # and companies, not for people
    remember: Optional[bool] = None


@dataclass
class MatchDecision:
    inflow_id: str
    # None: it does not pay back any expense
    expense_id: Optional[str] = None
    # Forget the decision and let the engine choose again
    forget: bool = False


@dataclass
class SplitPart:
    category: str
    amount: float
    note: Optional[str] = None


@dataclass
class SplitChange:
    movement_id: str
    # An empty list undoes the split
    parts: list[SplitPart] = field(default_factory=list)


@dataclass
class ExclusionChange:
    movement_id: str
    excluded: bool


@dataclass
class BusinessChange:
    movement_id: str
    business: bool
    remember: bool = False


@dataclass
class BudgetChange:
    category: str
    # None removes it
    amount: Optional[float] = None
    plan: bool = False


@dataclass
class PocketChange:
    name: str
    # None forgets the balance
    balance: Optional[float] = None


@dataclass
class SpendingChange:
    """Partial change of the spending configuration. What is not set is kept."""

    categories: list[CategoryAssignment] = field(default_factory=list)
    forget_merchants: list[str] = field(default_factory=list)
    matches: list[MatchDecision] = field(default_factory=list)
    splits: list[SplitChange] = field(default_factory=list)
    exclusions: list[ExclusionChange] = field(default_factory=list)
    business: list[BusinessChange] = field(default_factory=list)
    budgets: list[BudgetChange] = field(default_factory=list)
    pockets: list[PocketChange] = field(default_factory=list)
    context: Optional[str] = None
    investment_notes: Optional[str] = None
    emergency_months: Optional[float] = None


class _Changes:
    def __init__(self, config: ExpenseAnalysisConfig, ledger: Ledger):
        self.config = config
        self.movements = {m.id: m for m in ledger.movements}
        # A split movement is only in the ledger through its parts
        self.totals = {}
        for movement in ledger.movements:
            if movement.parent_id:
                self.totals[movement.parent_id] = round2(
                    self.totals.get(movement.parent_id, 0) + movement.amount
                )

    def find(self, movement_id: str) -> Movement:
        movement = self.movements.get(movement_id)
        if movement is None:
            raise TransactionNotFound(movement_id)
        return movement

    def amount(self, movement_id: str) -> float:
        if movement_id in self.totals:
            return self.totals[movement_id]
        return self.find(movement_id).amount

    def categorize(self, item: CategoryAssignment) -> None:
        movement = self.find(item.movement_id)
        allowed = INFLOW_CATEGORIES if movement.amount > 0 else OUTFLOW_CATEGORIES
        if item.category not in allowed:
            kind = "income" if movement.amount > 0 else "an expense"
            raise ValueError(
                f"'{item.category}' cannot be assigned to {kind}. "
                f"Use one of: {', '.join(allowed)}"
            )
        if movement.parent_id:
            self._categorize_part(movement, item.category)
            return
        remember = (
            item.remember
            if item.remember is not None
            else bool(movement.merchant) and movement.amount < 0
        )
        overrides = [o for o in self.config.overrides if o.txId != movement.id]
        rules = self.config.merchantRules
        if remember and movement.party:
            key = movement.party_key
            rules = [r for r in rules if r.merchant != key] + [
                ExpenseMerchantRule(merchant=key, category=item.category)
            ]
        else:
            overrides.append(
                ExpenseCategoryOverride(txId=movement.id, category=item.category)
            )
        self.config = replace(self.config, overrides=overrides, merchantRules=rules)

    def _categorize_part(self, movement: Movement, category: str) -> None:
        part_id = movement.id.removeprefix(movement.parent_id).lstrip(":")
        splits = []
        for split in self.config.splits:
            if split.parentId == movement.parent_id:
                parts = [
                    replace(p, category=category) if p.id == part_id else p
                    for p in split.parts
                ]
                if part_id not in {p.id for p in parts}:
                    parts.append(
                        ExpenseSplitPart(
                            id=uuid4().hex[:8],
                            category=category,
                            amount=abs(movement.amount),
                        )
                    )
                split = replace(split, parts=parts)
            splits.append(split)
        self.config = replace(self.config, splits=splits)

    def match(self, item: MatchDecision) -> None:
        inflow = self.find(item.inflow_id)
        if inflow.amount <= 0:
            raise ValueError("inflow_id has to be money received")
        if item.expense_id and self.amount(split_parent_id(item.expense_id)) >= 0:
            raise ValueError("expense_id has to be an expense")
        matches = [m for m in self.config.matches if m.inflowId != item.inflow_id]
        if not item.forget:
            matches.append(
                ExpenseMatch(
                    inflowId=item.inflow_id,
                    expenseId=split_parent_id(item.expense_id)
                    if item.expense_id
                    else None,
                )
            )
        self.config = replace(self.config, matches=matches)

    def split(self, item: SplitChange) -> None:
        parent = split_parent_id(item.movement_id)
        total = self.amount(parent)
        if total >= 0:
            raise ValueError("Only expenses can be split")
        for part in item.parts:
            if part.category not in OUTFLOW_CATEGORIES:
                raise ValueError(f"Unknown expense category '{part.category}'")
            if part.amount <= 0:
                raise ValueError("The amount of each part has to be positive")
        if sum(p.amount for p in item.parts) > abs(total) + 0.01:
            raise ValueError(f"The parts exceed the movement amount ({abs(total)})")
        splits = [s for s in self.config.splits if s.parentId != parent]
        if item.parts:
            splits.append(
                ExpenseTxSplit(
                    parentId=parent,
                    parts=[
                        ExpenseSplitPart(
                            id=uuid4().hex[:8],
                            category=p.category,
                            amount=round2(p.amount),
                            note=p.note,
                        )
                        for p in item.parts
                    ],
                )
            )
        self.config = replace(self.config, splits=splits)

    def exclude(self, item: ExclusionChange) -> None:
        self.find(item.movement_id)
        excluded = [i for i in self.config.excluded if i != item.movement_id]
        if item.excluded:
            excluded.append(item.movement_id)
        self.config = replace(self.config, excluded=excluded)

    def mark_business(self, item: BusinessChange) -> None:
        movement = self.find(item.movement_id)
        key = split_parent_id(movement.id)
        merchants = list(self.config.businessMerchants)
        single = {k: v for k, v in self.config.businessMovements.items() if k != key}
        if item.remember and movement.party:
            merchants = [m for m in merchants if m != movement.party_key]
            if item.business:
                merchants.append(movement.party_key)
        else:
            single[key] = item.business
        self.config = replace(
            self.config, businessMerchants=merchants, businessMovements=single
        )

    def budget(self, item: BudgetChange) -> None:
        # Next month's plan has incomes too
        allowed = (
            (*CONSUMPTION_CATEGORIES, *INCOME_CATEGORIES)
            if item.plan
            else CONSUMPTION_CATEGORIES
        )
        if item.category not in allowed:
            raise ValueError(f"'{item.category}' cannot have a budget")
        if item.amount is not None and item.amount <= 0:
            raise ValueError("The budget has to be positive")
        key = "budgets"
        if item.plan:
            key = "planIncomes" if item.category in INCOME_CATEGORIES else "planBudgets"
        items = [b for b in getattr(self.config, key) if b.category != item.category]
        if item.amount is not None:
            items.append(ExpenseBudget(category=item.category, amount=item.amount))
        self.config = replace(self.config, **{key: items})

    def pocket(self, item: PocketChange, today: date) -> None:
        if item.balance is not None and item.balance < 0:
            raise ValueError("The balance cannot be negative")
        name = " ".join(item.name.split())
        pockets = [
            p for p in self.config.savingsPockets if p.name.lower() != name.lower()
        ]
        if item.balance is not None:
            pockets.append(
                ExpenseSavingsPocket(name=name, balance=item.balance, date=today)
            )
        self.config = replace(self.config, savingsPockets=pockets)


def apply_change(
    config: ExpenseAnalysisConfig, change: SpendingChange, ledger: Ledger, today: date
) -> ExpenseAnalysisConfig:
    changes = _Changes(config, ledger)
    for item in change.categories:
        if item.category not in ALL_CATEGORIES:
            raise ValueError(f"Unknown category '{item.category}'")
        changes.categorize(item)
    for item in change.matches:
        changes.match(item)
    for item in change.splits:
        changes.split(item)
    for item in change.exclusions:
        changes.exclude(item)
    for item in change.business:
        changes.mark_business(item)
    for item in change.budgets:
        changes.budget(item)
    for item in change.pockets:
        changes.pocket(item, today)

    config = changes.config
    if change.forget_merchants:
        keys = {merchant_key(name) for name in change.forget_merchants}
        config = replace(
            config,
            merchantRules=[r for r in config.merchantRules if r.merchant not in keys],
        )
    if change.context is not None:
        config = replace(config, context=change.context.strip() or None)
    if change.investment_notes is not None:
        config = replace(
            config, investmentNotes=change.investment_notes.strip() or None
        )
    if change.emergency_months is not None:
        if not 0 <= change.emergency_months <= 36:
            raise ValueError("emergency_months has to be between 0 and 36")
        config = replace(config, emergencyMonths=change.emergency_months)
    return config
