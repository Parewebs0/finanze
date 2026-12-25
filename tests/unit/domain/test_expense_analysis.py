import json
from datetime import date, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from dateutil.tz import tzlocal
from domain.categorizer import CATEGORY_IDS
from domain.dezimal import Dezimal
from domain.entity import Entity, EntityOrigin, EntityType
from domain.expense_analysis import (
    EXPENSE_CATEGORIES,
    INCOME_CATEGORIES,
    CategorizeMovement,
    ExpenseAnalysisQuery,
    ExpenseConfigChange,
    SplitMovementPart,
    analyze,
    apply_change,
    build_movements,
    drop_internal_transfers,
)
from domain.fetch_record import DataSource
from domain.global_position import ProductType
from domain.settings import ExpenseAnalysisConfig, ExpenseBudget
from domain.transactions import AccountTx, TransferPair, TxType

PARITY_FILE = Path(__file__).parents[2] / "resources" / "expense_analysis_parity.json"
BANK = Entity(
    id=UUID(int=1),
    name="Santander",
    natural_id="BSCHESMMXXX",
    type=EntityType.FINANCIAL_INSTITUTION,
    origin=EntityOrigin.EXTERNALLY_PROVIDED,
    icon_url=None,
)


def _tx(day, tx_type, amount, name, tx_id=None, **kwargs) -> AccountTx:
    return AccountTx(
        id=tx_id or uuid4(),
        ref=str(uuid4()),
        name=name,
        amount=Dezimal(str(amount)),
        currency="EUR",
        type=tx_type,
        date=datetime.combine(day, datetime.min.time(), tzinfo=tzlocal()),
        entity=BANK,
        source=DataSource.REAL,
        product_type=ProductType.ACCOUNT,
        fees=Dezimal(0),
        retentions=Dezimal(0),
        **kwargs,
    )


def _same_currency(amount, _currency):
    return amount


def test_matches_the_figures_of_the_analysis_page():
    data = json.loads(PARITY_FILE.read_text())
    expected = data["expected"]
    txs = [
        _tx(
            date.fromisoformat(raw["date"]),
            TxType(raw["type"]),
            raw["amount"],
            raw["name"],
            tx_id=UUID(f"00000000-0000-0000-0000-{raw['n']:012d}"),
            counterparty=raw.get("counterparty"),
            linked_tx=raw.get("linked_tx"),
            transfer_pair=TransferPair(tx_id=UUID(raw["transfer_pair"]))
            if raw.get("transfer_pair")
            else None,
        )
        for raw in data["txs"]
    ]
    config = ExpenseAnalysisConfig(**data["config"])

    result = analyze(
        build_movements(txs, config, _same_currency, "EUR"),
        config,
        ExpenseAnalysisQuery(
            currency="EUR",
            from_date=date.fromisoformat(data["from_date"]),
            to_date=date.fromisoformat(data["to_date"]),
        ),
        date.fromisoformat(data["today"]),
    )

    assert result.totals.income == expected["income"]
    assert result.totals.expenses == expected["expenses"]
    assert result.totals.invested == expected["invested"]
    assert result.totals.invested_rate_pct == expected["invested_rate_pct"]
    assert {c.category: c.total for c in result.by_category} == expected["by_category"]
    assert result.previous.income == expected["previous"]["income"]
    assert result.previous.expenses == expected["previous"]["expenses"]
    assert {k: v.value for k, v in result.rule_50_30_20.items()} == expected["rule"]
    assert {
        b.category: {"spent": b.spent, "remaining": b.remaining, "pct": b.pct_used}
        for b in result.budgets
    } == expected["budgets"]
    assert sorted(
        (r.concept, r.category, r.avg_amount, r.months_seen, r.times)
        for r in result.recurring
    ) == sorted(
        (r["concept"], r["category"], r["avg"], r["months"], r["times"])
        for r in expected["recurring"]
    )
    evolution = {p.month: [p.income, p.expenses] for p in result.evolution}
    assert len(evolution) == 12
    for month, values in expected["evolution"].items():
        assert evolution[month] == values
    top = result.top_merchants[0]
    assert (top.concept, top.total, top.count) == tuple(
        expected["top_merchant"].values()
    )
    assert result.uncategorized_count == expected["uncategorized_count"]
    assert result.excluded_count == 1


def test_consumption_leaves_out_own_transfers_and_investments():
    day = date(2026, 5, 10)
    config = ExpenseAnalysisConfig()
    txs = [
        _tx(day, TxType.INFLOW, 1000, "Ingreso"),
        _tx(day, TxType.OUTFLOW, 100, "Compra"),
        _tx(day, TxType.OUTFLOW, 300, "Fondo", linked_tx="x"),
        _tx(day, TxType.OUTFLOW, 50, "Traspaso", transfer_pair=TransferPair(uuid4())),
    ]
    totals = analyze(
        build_movements(txs, config, _same_currency, "EUR"),
        config,
        ExpenseAnalysisQuery("EUR", date(2026, 5, 1), date(2026, 5, 31)),
        date(2026, 5, 31),
    ).totals

    assert totals.expenses == 450
    assert totals.consumption == 100
    assert totals.kept_rate_pct == 90
    assert totals.invested_rate_pct == 30


def test_transfers_between_analyzed_accounts_are_dropped_with_both_legs():
    day = date(2026, 5, 10)
    out_id, in_id = uuid4(), uuid4()
    sent = _tx(day, TxType.OUTFLOW, 50, "A", out_id, transfer_pair=TransferPair(in_id))
    received = _tx(
        day, TxType.INFLOW, 50, "A", in_id, transfer_pair=TransferPair(out_id)
    )
    other = _tx(day, TxType.OUTFLOW, 5, "Café")

    assert drop_internal_transfers([sent, received, other]) == ([other], 2)
    # Only one side in scope: the money did leave the analyzed account
    assert drop_internal_transfers([sent, other]) == ([sent, other], 0)


def test_the_categorizer_knows_every_category():
    assert CATEGORY_IDS == set(INCOME_CATEGORIES) | set(EXPENSE_CATEGORIES)


def test_changes_keep_the_rest_of_the_configuration():
    config = ExpenseAnalysisConfig(
        budgets=[ExpenseBudget("groceries", 100), ExpenseBudget("leisure", 50)],
        context="notes",
    )
    config = apply_change(
        config, ExpenseConfigChange(categorize=[CategorizeMovement("a", "pets")])
    )
    config = apply_change(
        config, ExpenseConfigChange(categorize=[CategorizeMovement("a", "health")])
    )
    config = apply_change(
        config, ExpenseConfigChange(budget=ExpenseBudget("groceries", 200))
    )
    config = apply_change(
        config,
        ExpenseConfigChange(split_id="b", split_parts=[SplitMovementPart("pets", 5)]),
    )

    assert [(o.txId, o.category) for o in config.overrides] == [("a", "health")]
    assert {b.category: b.amount for b in config.budgets} == {
        "leisure": 50,
        "groceries": 200,
    }
    assert config.splits[0].parentId == "b"
    assert config.context == "notes"
    assert apply_change(config, ExpenseConfigChange(split_id="b")).splits == []


@pytest.mark.parametrize("category", ["salary", "nope"])
def test_expenses_cannot_get_an_income_or_unknown_category(category):
    with pytest.raises(ValueError):
        apply_change(
            ExpenseAnalysisConfig(),
            ExpenseConfigChange(categorize=[CategorizeMovement("a", category)]),
        )
