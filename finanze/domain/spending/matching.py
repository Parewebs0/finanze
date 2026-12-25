"""Pairs money received with the expense it pays back."""

from collections import defaultdict
from typing import Optional

from domain.settings import ExpenseAnalysisConfig
from domain.spending.categories import (
    BIZUM_RECEIVED,
    INVOICES,
    OWN_TRANSFER,
    REFUNDS,
    SALARY,
    SHAREABLE_CATEGORIES,
    UNCATEGORIZED,
    CategoryGroup,
)
from domain.spending.concept import MovementKind, fold
from domain.spending.rules import note_topic
from domain.spending.ledger import (
    CategorySource,
    MatchKind,
    Movement,
    MovementMatch,
    round2,
    split_parent_id,
)

AUTO_SCORE = 0.8
SUGGEST_SCORE = 0.5
REFUND_DAYS = 90
REVERSAL_DAYS = 10
# People usually pay back within days; some send the money before dinner
SHARE_DAYS_AFTER = 10
SHARE_DAYS_BEFORE = 2
MAX_PARTICIPANTS = 12
MIN_WORD = 4
_DECIDED = (CategorySource.USER, CategorySource.ASSISTANT)
LEARNED_TIMES = 2
_COMMON_WORDS = {
    "bizum", "pago", "compra", "cosas", "gracias", "concepto", "para", "restaurante",
    "supermercado", "tienda", "madrid", "barcelona", "valencia", "sevilla",
}  # fmt: skip


def _words(*texts: Optional[str]) -> set[str]:
    return {
        word
        for text in texts
        for word in fold(text).split()
        if len(word) >= MIN_WORD and word not in _COMMON_WORDS
    }


def _shared_word(inflow: Movement, expense: Movement) -> Optional[str]:
    """Word of the note naming the expense. Banks cut names, so a common start
    is enough: "Pepito" names "El Bar De Pepi"."""
    names = _words(expense.merchant, expense.note)
    for word in _words(inflow.note):
        for name in names:
            if word.startswith(name) or name.startswith(word):
                return word
    return None


def _is_share(amount: float, total: float, people: int) -> bool:
    share = total / people
    return abs(amount - share) <= max(0.15, share * 0.01)


def _can_pay_back(movement: Movement) -> bool:
    return movement.amount > 0 and movement.category == BIZUM_RECEIVED


def _can_be_shared(movement: Movement) -> bool:
    return (
        movement.amount < 0
        and movement.group == CategoryGroup.EXPENSE
        and movement.category in SHAREABLE_CATEGORIES
        and movement.kind != MovementKind.CASH
    )


def _habit(inflow: Movement) -> tuple:
    """Same person and same words or, without them, the same amount."""
    return inflow.party_key, fold(inflow.note) or inflow.amount


def _talks_about_something_else(inflow: Movement, expense: Movement) -> bool:
    meant = note_topic(inflow.note)
    return (
        meant is not None
        and expense.category not in (UNCATEGORIZED, meant)
        and not _shared_word(inflow, expense)
    )


class _Matcher:
    def __init__(self, movements: list[Movement], config: ExpenseAnalysisConfig):
        self.movements = movements
        self.by_id = {m.id: m for m in movements}
        self.left = {m.id: abs(m.amount) for m in movements if m.amount < 0}
        self.applied: list[MovementMatch] = []
        self.suggested: list[MovementMatch] = []
        self.used: set[str] = set()
        # One payment may cover several expenses
        self.decided: dict[str, list[str]] = defaultdict(list)
        for match in config.matches:
            self.decided[match.inflowId] += [match.expenseId] if match.expenseId else []
        self.unspent = {m.id: m.amount for m in movements if m.amount > 0}
        self.assisted = {m.inflowId for m in config.matches if m.byAssistant}
        self.rejected = {(m.inflowId, m.expenseId) for m in config.rejectedMatches}

    def add(
        self,
        inflow: Movement,
        expense: Movement,
        kind: MatchKind,
        score: float,
        reason: str,
        confirmed: bool = False,
    ) -> None:
        amount = round2(min(self.unspent[inflow.id], self.left[expense.id]))
        if amount <= 0:
            return
        if inflow.source in _DECIDED and not confirmed:
            # Somebody already looked at it: propose, never decide
            score = min(score, AUTO_SCORE - 0.01)
        match = MovementMatch(
            inflow_id=inflow.id,
            expense_id=expense.id,
            kind=kind,
            amount=amount,
            score=round(score, 2),
            reason=reason,
            confirmed=confirmed,
            by_assistant=confirmed and inflow.id in self.assisted,
        )
        self.used.add(inflow.id)
        self.left[expense.id] = round2(self.left[expense.id] - amount)
        self.unspent[inflow.id] = round2(self.unspent[inflow.id] - amount)
        (self.applied if score >= AUTO_SCORE else self.suggested).append(match)

    def free(self, movement: Movement) -> bool:
        return (
            movement.id not in self.used
            and movement.id not in self.decided
            and (
                movement.source not in _DECIDED
                # Saying that it came from a friend does not say what it pays
                or movement.category == BIZUM_RECEIVED
            )
        )

    def fits(self, inflow: Movement, expense: Movement) -> bool:
        return (
            self.left[expense.id] + 0.01 >= inflow.amount
            and (inflow.id, split_parent_id(expense.id)) not in self.rejected
        )

    # Decisions of the user go first
    def decisions(self) -> None:
        for inflow_id, expense_ids in self.decided.items():
            inflow = self.by_id.get(inflow_id)
            for expense_id in expense_ids:
                expense = self.by_id.get(expense_id)
                if inflow and expense and inflow.amount > 0 > expense.amount:
                    self.add(
                        inflow, expense, MatchKind.REIMBURSEMENT, 1, "confirmed", True
                    )

    def learned(self) -> None:
        """What was confirmed twice is done alone the next time: a flatmate who
        pays the internet every month with the same note."""
        seen: dict[tuple, list[set[str]]] = defaultdict(list)
        for inflow_id, expense_ids in self.decided.items():
            inflow = self.by_id.get(inflow_id)
            paid = {self.by_id[e].party_key for e in expense_ids if e in self.by_id}
            if inflow and paid:
                seen[_habit(inflow)].append(paid)
        for inflow in self.movements:
            times = seen.get(_habit(inflow), [])
            if len(times) < LEARNED_TIMES or not (
                _can_pay_back(inflow) and self.free(inflow)
            ):
                continue
            # Only what is common to every time
            expenses = []
            for key in sorted(set.intersection(*times)):
                near = [
                    m
                    for m in self.movements
                    if m.party_key == key
                    and _can_be_shared(m)
                    and self.left[m.id] > 0
                    and (inflow.id, split_parent_id(m.id)) not in self.rejected
                    and abs((inflow.date - m.date).days) <= SHARE_DAYS_AFTER
                ]
                if near:
                    expenses.append(
                        min(near, key=lambda m: abs((inflow.date - m.date).days))
                    )
            if not expenses:
                continue
            whole = sum(self.left[m.id] for m in expenses)
            # A bit more than the bills is rounding; much more is another thing
            score = 0.92 if inflow.amount <= whole * 1.05 else 0.6
            for expense in expenses:
                self.add(inflow, expense, MatchKind.REIMBURSEMENT, score, "learned")

    def reversals(self) -> None:
        for inflow in self.movements:
            if inflow.kind != MovementKind.REVERSAL or not self.free(inflow):
                continue
            candidates = [
                m
                for m in self.movements
                if m.amount == -inflow.amount
                and m.kind in (MovementKind.TRANSFER, MovementKind.BIZUM)
                and 0 <= (inflow.date - m.date).days <= REVERSAL_DAYS
                and self.left[m.id] == inflow.amount
                # Paired transfers did arrive
                and not (
                    m.category == OWN_TRANSFER and m.source == CategorySource.MATCH
                )
            ]
            if candidates:
                closest = min(candidates, key=lambda m: (inflow.date - m.date).days)
                self.add(inflow, closest, MatchKind.REVERSAL, 0.95, "sameAmount")

    def refunds(self) -> None:
        purchases = defaultdict(list)
        for movement in self.movements:
            if movement.amount < 0 and movement.merchant:
                purchases[movement.party_key].append(movement)
        for inflow in self.movements:
            if (
                inflow.amount <= 0
                or not inflow.merchant
                or inflow.category in (SALARY, INVOICES, OWN_TRANSFER)
                or not self.free(inflow)
            ):
                continue
            candidates = [
                m
                for m in purchases.get(inflow.party_key, [])
                if 0 <= (inflow.date - m.date).days <= REFUND_DAYS
                and self.fits(inflow, m)
            ]
            if not candidates:
                continue
            exact = [m for m in candidates if m.amount == -inflow.amount]
            best = min(exact or candidates, key=lambda m: (inflow.date - m.date).days)
            is_refund = inflow.category == REFUNDS
            score = 0.95 if exact else 0.85 if is_refund else 0.6
            self.add(inflow, best, MatchKind.REFUND, score, "sameMerchant")

    def shared_expenses(self) -> None:
        inflows = [m for m in self.movements if _can_pay_back(m) and self.free(m)]
        expenses = [m for m in self.movements if _can_be_shared(m)]
        options = []
        for expense in expenses:
            total = abs(expense.amount)
            near = [
                m
                for m in inflows
                if -SHARE_DAYS_BEFORE
                <= (m.date - expense.date).days
                <= SHARE_DAYS_AFTER
                and self.fits(m, expense)
                and not _talks_about_something_else(m, expense)
            ]
            named = [(m, word) for m in near if (word := _shared_word(m, expense))]
            named_ids = {m.id for m, _ in named}
            for people in range(2, MAX_PARTICIPANTS + 1):
                group = [m for m in near if _is_share(m.amount, total, people)]
                # The same person does not pay twice their part
                payers: dict[str, Movement] = {}
                for movement in sorted(
                    group,
                    key=lambda m: (
                        m.id not in named_ids,
                        abs((m.date - expense.date).days),
                    ),
                ):
                    payers.setdefault(movement.party_key, movement)
                group = list(payers.values())[: people - 1]
                if not group:
                    continue
                score = self._group_score(
                    len(group), people, any(m.id in named_ids for m in group)
                )
                distance = sum(abs((m.date - expense.date).days) for m in group) / len(
                    group
                )
                options.append(
                    (score - distance * 0.01, len(group), expense, group, people)
                )
            for movement in near:
                # Someone asked them to buy it: a ticket, a gift...
                if movement.amount == total and total % 1:
                    days = abs((movement.date - expense.date).days)
                    options.append(
                        (0.7 - days * 0.01, 1, expense, [movement], "sameAmount")
                    )
            for movement, word in named:
                days = abs((movement.date - expense.date).days)
                options.append(
                    (0.86 - days * 0.005, 1, expense, [movement], f"note:{word}")
                )

        options.sort(key=lambda o: (o[0], o[1]), reverse=True)
        for score, _, expense, group, reason in options:
            if score < SUGGEST_SCORE:
                break
            if any(m.id in self.used for m in group):
                continue
            if sum(m.amount for m in group) > self.left[expense.id] + 0.01:
                continue
            text = reason if isinstance(reason, str) else f"share:{reason}"
            for movement in group:
                self.add(
                    movement, expense, MatchKind.REIMBURSEMENT, min(score, 0.98), text
                )

    @staticmethod
    def _group_score(paid: int, people: int, named: bool) -> float:
        """A single payment equal to half or a third of something may be chance;
        several people paying the same exact part is not."""
        if paid >= 2:
            score = 0.84 + 0.1 * paid / (people - 1)
        else:
            score = {2: 0.68, 3: 0.58, 4: 0.52}.get(people, 0.3)
        return min(0.98, score + (0.25 if named else 0))


def find_matches(
    movements: list[Movement], config: ExpenseAnalysisConfig
) -> tuple[list[MovementMatch], list[MovementMatch]]:
    matcher = _Matcher(movements, config)
    matcher.decisions()
    matcher.reversals()
    matcher.learned()
    matcher.refunds()
    matcher.shared_expenses()
    return matcher.applied, matcher.suggested
