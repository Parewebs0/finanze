from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from dateutil.tz import tzlocal
from domain.dezimal import Dezimal
from domain.entity import Entity, EntityOrigin, EntityType
from domain.fetch_record import DataSource
from domain.global_position import ProductType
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
from domain.spending.analysis import (
    SpendingQuery,
    analyze,
    business_summary,
    previous_period,
    recurring_charges,
    review,
)
from domain.spending.categories import ALL_CATEGORIES, CATEGORY_CRITERIA
from domain.spending.concept import MovementKind, is_company, read_concept
from domain.spending.insights import (
    ConnectionStatus,
    InsightKind,
    build_overview,
    find_insights,
    pocket_balances,
)
from domain.spending.ledger import CategorySource, build_ledger
from domain.spending.rules import merchant_category, note_category
from domain.transactions import AccountTx, TransferPair, TxType

DAY = date(2026, 5, 10)
TODAY = date(2026, 5, 20)


def _bank(name="Banco Uno", number=1):
    return Entity(
        id=UUID(int=number),
        name=name,
        natural_id=None,
        type=EntityType.FINANCIAL_INSTITUTION,
        origin=EntityOrigin.EXTERNALLY_PROVIDED,
        icon_url=None,
    )


def tx(name, amount, day=DAY, tx_type=None, entity=None, **kwargs) -> AccountTx:
    return AccountTx(
        id=kwargs.pop("id", None) or uuid4(),
        ref=str(uuid4()),
        name=name,
        amount=Dezimal(str(abs(amount))),
        currency="EUR",
        type=tx_type or (TxType.INFLOW if amount > 0 else TxType.OUTFLOW),
        date=datetime.combine(day, datetime.min.time(), tzinfo=tzlocal()),
        entity=entity or _bank(),
        source=DataSource.REAL,
        product_type=ProductType.ACCOUNT,
        fees=Dezimal(0),
        retentions=Dezimal(0),
        **kwargs,
    )


def ledger(txs, **config):
    return build_ledger(
        txs, ExpenseAnalysisConfig(**config), lambda amount, _: amount, "EUR"
    )


def find(result, item):
    return next(m for m in result.movements if m.id == str(item.id))


def analysis(result, start=date(2026, 5, 1), end=date(2026, 5, 31), **config):
    return analyze(
        result,
        ExpenseAnalysisConfig(**config),
        SpendingQuery("EUR", start, end),
        TODAY,
    )


class TestConcept:
    @pytest.mark.parametrize(
        "text, kind, party, note",
        [
            ("PAGO MOVIL EN BAR LOLA, SORIA ES, TARJ. :*1234", "card", "Bar Lola", None),
            (
                "COMPRA PAYPAL *TIENDA, Amsterdam, TARJETA 4111111111111111 , COMISION 0,00",
                "card",
                "Tienda",
                None,
            ),
            ("COMPRA WWW.AMAZON*4E9QP8Q05, LUXEMBOURG", "card", "Amazon", None),
            ("BIZUM DE ANA RUIZ CONCEPTO Cena", "bizum", "Ana Ruiz", "Cena"),
            ("BIZUM A FAVOR DE ANA RUIZ CONCEPTO: Sin concepto", "bizum", "Ana Ruiz", None),
            (
                "TRANSFERENCIA INMEDIATA A FAVOR DE Álvaro Pérez CONCEPTO Casa",
                "transfer",
                "Álvaro Pérez",
                "Casa",
            ),
            (
                "TRANSFERENCIA DE DEMO LABS S.L., CONCEPTO Nómina.",
                "transfer",
                "Demo Labs S.L",
                "Nómina",
            ),
            ("Enviada desde Revolut To Ana Ruiz", "transfer", "Ana Ruiz", "Enviada desde Revolut"),
            ("RETROCESIÓN TRANSFERENCIA INMEDIATA", "reversal", None, None),
            ("REINTEGRO EN CAJERO 0049", "cash", None, None),
            ("DEVOLUCION COMPRA EN ZARA, MADRID", "refund", "Zara", None),
            ("RECIBO IBERDROLA CLIENTES, S.A.U", "directDebit", "Iberdrola Clientes", None),
            ("Mercadona", "other", "Mercadona", None),
        ],
    )  # fmt: skip
    def test_reads_what_banks_write(self, text, kind, party, note):
        concept = read_concept(text)
        assert concept.kind == MovementKind(kind)
        assert (concept.merchant or concept.person) == party
        assert concept.note == note

    @pytest.mark.parametrize(
        "text",
        ["To Cuenta Remunerada", "From Cuenta Remunerada", "Savings Vault topup"],
    )
    def test_recognizes_savings_spaces(self, text):
        assert read_concept(text).pocket

    def test_a_shop_named_like_a_savings_space_is_a_shop(self):
        concept = read_concept("PAGO MOVIL EN LA HUCHA, MADRID ES")
        assert concept.pocket is None and concept.merchant == "La Hucha"

    def test_tells_companies_from_people(self):
        assert is_company("Demo Labs S.L") and is_company("DEMO SA")
        assert not is_company("Ana Sala") and not is_company("Lisa Pérez")

    @pytest.mark.parametrize(
        "name, category",
        [
            ("Mercadona B El", "groceries"),
            ("Pmntsbveats", "restaurants"),
            ("Uberpayment", "transport"),
            ("Es Garceran", "transport"),
            ("Heroes Del Saba", None),
            ("Inderma", "health"),
            ("Coinbase", "savingsInvestment"),
            ("Metro De Madrid", "transport"),
            ("Universidad", "education"),
        ],
    )
    def test_built_in_merchants(self, name, category):
        assert merchant_category(name) == category

    def test_notes(self):
        assert note_category("Casa y Wifi") == "housing"
        assert note_category("Spotify") == "subscriptions"
        assert note_category("xyz") is None

    def test_every_category_is_described(self):
        assert set(CATEGORY_CRITERIA) == set(ALL_CATEGORIES)


class TestCategories:
    def test_priority_user_then_merchant_then_rule(self):
        first, second = (tx("COMPRA EN MERCADONA, X", -5) for _ in range(2))
        third = tx("COMPRA EN LIDL, X", -5)
        result = ledger(
            [first, second, third],
            overrides=[ExpenseCategoryOverride(str(first.id), "pets")],
            merchantRules=[ExpenseMerchantRule("mercadona", "restaurants")],
        )
        assert (find(result, first).category, find(result, first).source) == (
            "pets",
            CategorySource.USER,
        )
        assert find(result, second).source == CategorySource.MERCHANT
        assert find(result, third).category == "groceries"

    def test_income_cannot_become_an_expense(self):
        income = tx("TRANSFERENCIA DE DEMO SL, CONCEPTO Nómina", 1000)
        result = ledger(
            [income], overrides=[ExpenseCategoryOverride(str(income.id), "pets")]
        )
        assert find(result, income).category == "salary"

    def test_an_employer_is_learned_from_a_single_named_paycheck(self):
        named = tx("TRANSFERENCIA DE DEMO LABS SL, CONCEPTO Nómina Bonus", 500)
        plain = tx("TRANSFERENCIA DE DEMO LABS SL, CONCEPTO 123", 2000)
        result = ledger([named, plain])
        assert find(result, plain).category == "salary"

    def test_clients_with_invoices_are_not_employers(self):
        txs = [
            tx(
                f"TRANSFERENCIA DE CLIENTE SL, CONCEPTO Factura {month}",
                900,
                date(2026, month, 3),
            )
            for month in (1, 2, 3, 4)
        ]
        result = ledger(txs)
        assert {m.category for m in result.movements} == {"invoices"}
        assert all(m.business for m in result.movements)

    def test_month_end_paycheck_counts_for_the_next_month(self):
        pay = tx("TRANSFERENCIA DE DEMO SL, CONCEPTO Nómina", 1000, date(2026, 4, 29))
        assert find(ledger([pay]), pay).period_date == date(2026, 5, 1)


class TestOwnMoney:
    def test_paired_transfers_and_the_own_name_are_not_spending(self):
        sent, received = uuid4(), uuid4()
        other = _bank("Banco Dos", 2)
        txs = [
            tx("TRANSFERENCIA A FAVOR DE Ana Gil Ros", -700, id=sent,
               transfer_pair=TransferPair(received)),
            tx("Payment from Ana Gil Ros", 700, id=received, entity=other,
               transfer_pair=TransferPair(sent)),
            # Never arrived to a connected account, but the name is known
            tx("TRANSFERENCIA INMEDIATA A FAVOR DE ANA GIL ROS", -47),
        ]  # fmt: skip
        result = ledger(txs)
        totals = analysis(result).totals
        assert (totals.income, totals.consumption, totals.saved) == (0, 0, 0)

    def test_a_namesake_with_one_common_surname_is_somebody_else(self):
        pair = uuid4()
        txs = [
            tx("TRANSFERENCIA A FAVOR DE Ana Gil Ros", -10, transfer_pair=TransferPair(pair)),
            tx("BIZUM A FAVOR DE LUIS GIL PAZ CONCEPTO: Sin concepto", -20),
        ]  # fmt: skip
        assert find(ledger(txs), txs[1]).category == "familyFriends"

    def test_savings_space_is_a_transfer_with_a_balance(self):
        txs = [
            tx("To Cuenta Remunerada", -1450, date(2026, 5, 2)),
            tx("From Cuenta Remunerada", 130, date(2026, 5, 9)),
        ]
        result = ledger(txs)
        totals = analysis(result).totals
        assert (totals.income, totals.consumption) == (0, 0)
        (pocket,) = pocket_balances(result, [], TODAY)
        assert (pocket.balance, pocket.is_minimum) == (1320, True)
        (pocket,) = pocket_balances(
            result,
            [ExpenseSavingsPocket("Cuenta Remunerada", 5000, date(2026, 5, 5))],
            TODAY,
        )
        assert (pocket.balance, pocket.is_minimum) == (4870, False)

    def test_a_savings_space_held_at_least_what_was_taken_out(self):
        txs = [
            tx("From Cuenta Remunerada", 300, date(2026, 5, 1)),
            tx("To Cuenta Remunerada", -100, date(2026, 5, 2)),
        ]
        (pocket,) = pocket_balances(ledger(txs), [], TODAY)
        assert pocket.balance == 100


class TestMatching:
    def test_a_bill_split_equally_only_costs_the_own_part(self):
        dinner = tx("PAGO MOVIL EN EL BAR DE PEPITO, SORIA ES", -132.70)
        friends = ["ANA RUIZ", "LUIS PAZ", "EVA SANZ", "LEO MAS", "INES POL"]
        notes = ["Comida", "Pepito", "Montaña", "Sin concepto", "Sin concepto"]
        amounts = [22.11, 22.11, 22.00, 22.11, 22.11]
        paid = [
            tx(f"BIZUM DE {name} CONCEPTO {note}", amount)
            for name, note, amount in zip(friends, notes, amounts)
        ]
        result = ledger([dinner, *paid])
        assert find(result, dinner).net_amount == pytest.approx(-22.26)
        assert {find(result, p).category for p in paid} == {"reimbursement"}
        totals = analysis(result).totals
        assert (totals.income, totals.consumption) == (0, 22.26)
        assert totals.reimbursed == 110.44

    def test_the_note_names_the_place(self):
        sushi = tx("PAGO MOVIL EN TIERRA SUSHI, SORIA ES", -36.30)
        other = tx("PAGO MOVIL EN BAR LOLA, SORIA ES", -49.50)
        paid = tx("BIZUM DE ANA RUIZ CONCEPTO sushi eva y yo", 24.75)
        result = ledger([sushi, other, paid])
        assert find(result, sushi).net_amount == pytest.approx(-11.55)
        assert find(result, other).net_amount == -49.50

    def test_a_lone_half_is_only_suggested(self):
        dinner = tx("PAGO MOVIL EN BAR LOLA, SORIA ES", -40)
        paid = tx("BIZUM DE ANA RUIZ CONCEPTO Sin concepto", 20)
        result = ledger([dinner, paid])
        assert find(result, dinner).net_amount == -40
        assert [s.expense_id for s in result.suggestions] == [str(dinner.id)]
        assert len(review(result, DAY, DAY).suggestions) == 1

    def test_decisions_are_final(self):
        dinner = tx("PAGO MOVIL EN BAR LOLA, SORIA ES", -40)
        paid = tx("BIZUM DE ANA RUIZ CONCEPTO Sin concepto", 20)
        accepted = ledger(
            [dinner, paid], matches=[ExpenseMatch(str(paid.id), str(dinner.id))]
        )
        assert find(accepted, dinner).net_amount == -20
        rejected = ledger([dinner, paid], matches=[ExpenseMatch(str(paid.id))])
        assert rejected.suggestions == []
        assert find(rejected, paid).category == "bizumReceived"

    def test_nobody_pays_back_more_than_the_expense(self):
        dinner = tx("PAGO MOVIL EN BAR LOLA, SORIA ES", -10)
        paid = [
            tx(f"BIZUM DE AMIGO {n} CONCEPTO lola", 9) for n in ("UNO", "DOS", "TRES")
        ]
        result = ledger([dinner, *paid])
        assert -10 <= find(result, dinner).net_amount <= 0

    def test_a_payment_long_after_is_not_matched(self):
        dinner = tx("PAGO MOVIL EN BAR LOLA, SORIA ES", -40)
        paid = tx("BIZUM DE ANA RUIZ CONCEPTO lola", 20, DAY + timedelta(days=30))
        result = ledger([dinner, paid])
        assert find(result, dinner).net_amount == -40 and not result.suggestions

    def test_reimbursement_counts_in_the_month_of_the_expense(self):
        dinner = tx("PAGO MOVIL EN BAR LOLA, SORIA ES", -40, date(2026, 4, 30))
        paid = tx("BIZUM DE ANA RUIZ CONCEPTO lola", 20, date(2026, 5, 2))
        result = ledger([dinner, paid])
        april = analysis(result, date(2026, 4, 1), date(2026, 4, 30)).totals
        may = analysis(result).totals
        assert april.consumption == 20
        assert (may.income, may.consumption) == (0, 0)

    def test_refund_and_reversal(self):
        shirt = tx("COMPRA EN ZARA, SORIA", -30, DAY - timedelta(days=20))
        refund = tx("DEVOLUCION COMPRA EN ZARA, SORIA", 30)
        sent = tx("TRANSFERENCIA INMEDIATA A FAVOR DE EVA SANZ", -47)
        back = tx("RETROCESIÓN TRANSFERENCIA INMEDIATA", 47)
        result = ledger([shirt, refund, sent, back])
        assert find(result, shirt).net_amount == 0
        assert find(result, sent).category == "cancelled"
        assert find(result, back).category == "cancelled"
        totals = analysis(result, date(2026, 4, 1), date(2026, 5, 31)).totals
        assert (totals.income, totals.consumption) == (0, 0)

    def test_split_shares_the_reimbursement(self):
        buy = tx("PAGO MOVIL EN BAR LOLA, SORIA ES", -100)
        paid = tx("BIZUM DE ANA RUIZ CONCEPTO lola", 50)
        result = ledger(
            [buy, paid],
            splits=[ExpenseTxSplit(str(buy.id), [ExpenseSplitPart("a", "pets", 40)])],
        )
        parts = {m.category: m.net_amount for m in result.movements if m.parent_id}
        assert parts == {"pets": -20, "restaurants": -30}


class TestAnalysis:
    def test_money_adds_up(self):
        txs = [
            tx("TRANSFERENCIA DE DEMO SL, CONCEPTO Nómina", 2000, date(2026, 5, 1)),
            tx("RECIBO ALQUILER PISO", -800),
            tx("PAGO MOVIL EN BAR LOLA, X", -200),
            tx("COMPRA PAYPAL *COINBASE, X", -300),
        ]
        result = analysis(ledger(txs), budgets=[ExpenseBudget("restaurants", 150)])
        totals = result.totals
        assert (totals.income, totals.consumption, totals.invested, totals.saved) == (
            2000,
            1000,
            300,
            1000,
        )
        assert totals.savings_rate_pct == 50
        assert {k: v.pct_of_income for k, v in result.rule_50_30_20.items()} == {
            "needs": 40,
            "wants": 10,
            "savings": 50,
        }
        assert sum(c.total for c in result.by_category) == totals.consumption
        assert sum(d.expenses for d in result.daily) == totals.consumption
        assert result.budgets[0].remaining == -50

    @pytest.mark.parametrize(
        "period, expected",
        [
            (((2026, 5, 1), (2026, 5, 20)), ((2026, 4, 1), (2026, 4, 20))),
            (((2026, 3, 1), (2026, 3, 31)), ((2026, 2, 1), (2026, 2, 28))),
            (((2026, 3, 1), (2026, 5, 20)), ((2025, 12, 1), (2026, 2, 20))),
            (((2026, 5, 10), (2026, 5, 12)), ((2026, 5, 7), (2026, 5, 9))),
        ],
    )
    def test_months_are_compared_with_months(self, period, expected):
        assert previous_period(*(date(*d) for d in period)) == tuple(
            date(*d) for d in expected
        )

    def test_excluded_movements_do_not_count(self):
        buy = tx("PAGO MOVIL EN BAR LOLA, X", -200)
        result = analysis(ledger([buy], excluded=[str(buy.id)]))
        assert result.totals.consumption == 0
        assert result.data_quality.excluded_count == 1

    def test_recurring_charges_are_monthly_and_a_price_rise_is_noticed(self):
        txs = [
            tx("COMPRA NETFLIX, X", -12.99, date(2026, m, 5)) for m in (1, 2, 3, 4)
        ] + [tx("COMPRA NETFLIX, X", -15.99, date(2026, 5, 5))]
        txs += [
            tx("COMPRA EN MERCADONA, X", -20, date(2026, m, d))
            for m in (3, 4, 5)
            for d in (1, 8, 15)
        ]
        result = ledger(txs)
        (charge,) = recurring_charges(result.movements, TODAY)
        assert (charge.name, charge.last_amount) == ("Netflix", 15.99)
        assert charge.next_date == date(2026, 6, 5)
        insights = find_insights(result, ExpenseAnalysisConfig(), "EUR", TODAY)
        rises = [a for a in insights.alerts if a.kind == InsightKind.PRICE_RISE]
        assert [(a.subject, a.reference) for a in rises] == [("Netflix", 12.99)]

    def test_a_shared_monthly_bill_only_counts_the_own_part(self):
        txs = []
        for month in (3, 4, 5):
            txs.append(tx("RECIBO INTERNET CASA", -40, date(2026, month, 3)))
            txs.append(
                tx("BIZUM DE ANA RUIZ CONCEPTO internet", 20, date(2026, month, 4))
            )
        (charge,) = recurring_charges(ledger(txs).movements, TODAY)
        assert charge.last_amount == 20

    def test_duplicates(self):
        txs = [tx("COMPRA EN ZARA, X", -59.95) for _ in range(2)]
        txs += [tx("COMPRA EN METRO, X", -6.10) for _ in range(2)]
        alerts = find_insights(
            ledger(txs), ExpenseAnalysisConfig(), "EUR", TODAY
        ).alerts
        found = [a for a in alerts if a.kind == InsightKind.DUPLICATE]
        assert [a.subject for a in found] == ["Zara"]

    def test_business_is_marked_and_candidates_are_only_proposed(self):
        server = tx("COMPRA DIGITALOCEAN.COM, X", -20)
        tool = tx("COMPRA GITHUB, X", -10)
        result = ledger([server, tool], businessMerchants=["digitalocean"])
        summary = business_summary(result, "EUR", DAY, DAY)
        assert summary.expenses == 20
        assert [m.id for m in summary.candidates] == [str(tool.id)]
        one = ledger(
            [server],
            businessMerchants=["digitalocean"],
            businessMovements={str(server.id): False},
        )
        assert business_summary(one, "EUR", DAY, DAY).expenses == 0

    def test_overview_keeps_the_emergency_fund_apart(self):
        txs = [
            tx("PAGO MOVIL EN BAR LOLA, X", -1000, date(2026, m, 10))
            for m in (1, 2, 3, 4)
        ]
        txs.append(tx("To Cuenta Remunerada", -500, date(2026, 5, 3)))
        overview = build_overview(
            ledger(txs),
            ExpenseAnalysisConfig(emergencyMonths=3),
            "EUR",
            TODAY,
            net_worth=10_000,
            breakdown={"ACCOUNT": 4000, "FUND": 6000},
            account_cash=4000,
            connections=[ConnectionStatus("Banco Uno", date(2026, 5, 22), 2)],
        )
        assert overview.net_worth == 10_500
        assert overview.cash == 4500
        assert overview.runway_months == 4.5
        assert overview.emergency_fund_target == 3000
        assert overview.investable_cash == 1500
        assert overview.alerts[0].kind == InsightKind.CONSENT_EXPIRING

    def test_nothing_to_analyze(self):
        result = analysis(ledger([]))
        assert result.totals.savings_rate_pct is None
        assert result.recurring == [] and len(result.evolution) == 12
        assert (
            find_insights(ledger([]), ExpenseAnalysisConfig(), "EUR", TODAY).forecast
            is None
        )
