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
    baseline_months,
    business_summary,
    covered_since,
    previous_period,
    recurring_charges,
    review,
)
from domain.spending.categories import ALL_CATEGORIES, CATEGORY_CRITERIA
from domain.spending.changes import (
    CategoryAssignment,
    MatchDecision,
    SpendingChange,
    apply_change,
)
from domain.spending.concept import MovementKind, is_company, merchant_key, read_concept
from domain.spending.insights import (
    ConnectionStatus,
    InsightKind,
    build_overview,
    find_insights,
    PlannedPayment,
    pocket_balances,
    tax_reserve,
)
from domain.spending.ledger import CategorySource, Purchase, build_ledger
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


def ledger(txs, purchases=None, **config):
    return build_ledger(
        txs,
        ExpenseAnalysisConfig(**config),
        lambda amount, _: amount,
        "EUR",
        purchases=purchases,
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
            ("REINTEGRO EN CAJERO 0049", "cash", "Cajero", None),
            ("DEVOLUCION COMPRA EN ZARA, MADRID", "refund", "Zara", None),
            ("RECIBO IBERDROLA CLIENTES, S.A.U", "directDebit", "Iberdrola Clientes", None),
            ("Mercadona", "other", "Mercadona", None),
            ("DEVOLUCION BIZUM A FAVOR DE ANA RUIZ CONCEPTO Sin concepto", "reversal", "Ana Ruiz", None),
            ("RECIBO DEMO MOVIL - DEMO MOVILES ESPANA SAU Nº RECIBO 0012 BBAAGG", "directDebit", "Demo Movil", None),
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

    @pytest.mark.parametrize(
        "text, name",
        [
            ("COMPRA GLOVO ABCDEFGH, X", "Glovo"),
            ("COMPRA GLOVO XY3ZKQWE, X", "Glovo"),
            ("COMPRA PAYPAL *PMNTSBVEATS, Amsterdam", "Uber Eats"),
            ("COMPRA PAYPAL *UBERPAYMENT, Amsterdam", "Uber"),
            ("COMPRA BIZUM TIENDA DEMO 09/11/2026, X", "Tienda Demo"),
            ("COMPRA FED. MONTA#ISMO, X", "Fed. Montañismo"),
            ("COMPRA LOOMISP*SALA DEMO, X", "Sala Demo"),
        ],
    )
    def test_the_same_shop_always_has_the_same_name(self, text, name):
        assert read_concept(text).merchant.lower() == name.lower()

    def test_the_legal_form_is_not_part_of_the_name(self):
        assert merchant_key("Tienda Demo S.L. Ma") == merchant_key("Tienda Demo")
        assert merchant_key("Luis Sala") == "luis sala"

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
            ("Uber Eats", "restaurants"),
            ("Uber", "transport"),
            ("Globalwok", "restaurants"),
            ("Tvfibra Telecom", "utilities"),
            ("Estacion De Ser", "transport"),
            ("Pago 3 Plazos", "debt"),
            ("Es Garceran", "transport"),
            ("Heroes Del Saba", None),
            ("Clinica Demo Derma", "health"),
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
            tx("To Cuenta Remunerada", -900, date(2026, 5, 2)),
            tx("From Cuenta Remunerada", 130, date(2026, 5, 9)),
        ]
        result = ledger(txs)
        totals = analysis(result).totals
        assert (totals.income, totals.consumption) == (0, 0)
        (pocket,) = pocket_balances(result, [], TODAY)
        assert (pocket.balance, pocket.is_minimum) == (770, True)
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
        dinner = tx("PAGO MOVIL EN EL BAR DE PEPITO, SORIA ES", -120.60)
        friends = ["ANA RUIZ", "LUIS PAZ", "EVA SANZ", "LEO MAS", "INES POL"]
        notes = ["Comida", "Pepito", "Montaña", "Sin concepto", "Sin concepto"]
        amounts = [20.1, 20.1, 20, 20.1, 20.1]
        paid = [
            tx(f"BIZUM DE {name} CONCEPTO {note}", amount)
            for name, note, amount in zip(friends, notes, amounts)
        ]
        result = ledger([dinner, *paid])
        assert find(result, dinner).net_amount == pytest.approx(-20.2)
        assert {find(result, p).category for p in paid} == {"reimbursement"}
        totals = analysis(result).totals
        assert (totals.income, totals.consumption) == (0, 20.2)
        assert totals.reimbursed == 100.4

    def test_the_note_names_the_place(self):
        sushi = tx("PAGO MOVIL EN TIERRA SUSHI, SORIA ES", -30)
        other = tx("PAGO MOVIL EN BAR LOLA, SORIA ES", -40)
        paid = tx("BIZUM DE ANA RUIZ CONCEPTO sushi eva y yo", 20)
        result = ledger([sushi, other, paid])
        assert find(result, sushi).net_amount == pytest.approx(-10)
        assert find(result, other).net_amount == -40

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

    def test_a_note_about_something_else_is_not_suggested(self):
        bill = tx("RECIBO DEMOFIBRA TELECOM", -30)
        paid = tx("BIZUM DE ANA RUIZ CONCEPTO chino", 15)
        assert ledger([bill, paid]).suggestions == []

    def test_a_ticket_bought_for_a_friend_is_suggested(self):
        ticket = tx("COMPRA BIZUM TICKETSWAP 08/05/2026, X", -28.75)
        paid = tx("BIZUM DE ANA RUIZ CONCEPTO Entrada", 28.75)
        (match,) = ledger([ticket, paid]).suggestions
        assert (match.reason, match.amount) == ("sameAmount", 28.75)

    def test_rejecting_a_pair_leaves_the_money_free_for_another(self):
        dinner = tx("PAGO MOVIL EN BAR LOLA, X", -30)
        paid = tx("BIZUM DE ANA RUIZ CONCEPTO Sin concepto", 15)
        before = ledger([dinner, paid])
        assert len(before.suggestions) == 1
        change = SpendingChange(
            matches=[MatchDecision(str(paid.id), str(dinner.id), reject=True)]
        )
        config = apply_change(ExpenseAnalysisConfig(), change, before, TODAY)
        assert ledger([dinner, paid], **vars(config)).suggestions == []
        lunch = tx("PAGO MOVIL EN BAR PEPA, X", -30.10)
        (match,) = ledger([dinner, lunch, paid], **vars(config)).suggestions
        assert match.expense_id == str(lunch.id)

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

    def test_rent_is_fixed_even_with_other_payments_to_the_same_person(self):
        txs = []
        for month in (3, 4, 5):
            txs.append(
                tx(
                    "TRANSFERENCIA A FAVOR DE EVA SANZ CONCEPTO Casa",
                    -370,
                    date(2026, month, 1),
                )
            )
            txs.append(
                tx(
                    "TRANSFERENCIA DE LUIS PAZ, CONCEPTO Casa",
                    50 if month != 5 else 60,
                    date(2026, month, 6),
                )
            )
        txs.append(tx("BIZUM A FAVOR DE EVA SANZ CONCEPTO: Sin concepto", -100))
        (charge,) = recurring_charges(ledger(txs).movements, TODAY)
        assert (charge.category, charge.last_amount) == ("housing", 310)

    def test_fuel_is_not_a_fixed_expense(self):
        txs = [
            tx("COMPRA REPSOL, X", -amount, date(2026, month, 7))
            for month, amount in ((3, 70), (4, 74), (5, 72))
        ]
        assert recurring_charges(ledger(txs).movements, TODAY) == []

    def test_averages_wait_until_the_main_bank_has_data(self):
        small, main = _bank("Pequeño", 2), _bank("Principal", 1)
        txs = [
            tx("COMPRA EN BAR LOLA, X", -20, date(2026, month, 5), entity=small)
            for month in (1, 2, 3, 4, 5)
        ]
        # It only shares movements since the end of March
        for day in (date(2026, 3, 28), date(2026, 4, 5), date(2026, 5, 5)):
            txs.append(tx("COMPRA EN IKEA, X", -900, day, entity=main))
        movements = ledger(txs).movements
        assert covered_since(movements, TODAY) == date(2026, 3, 28)
        assert [m.consumption for m in baseline_months(movements, TODAY)] == [920]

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

    def test_a_fine_is_never_a_business_candidate(self):
        fine = tx("COMPRA DGT SANCIONES INTERNET, X", -50)
        assert business_summary(ledger([fine]), "EUR", DAY, DAY).candidates == []

    def test_a_learned_merchant_applies_to_its_own_movement(self):
        # The name still starts with something that looks like a gateway
        odd = tx("COMPRA BIZUM LOOMISP TIENDA RARA, X", -20)
        before = ledger([odd])
        change = SpendingChange(categories=[CategoryAssignment(str(odd.id), "pets")])
        config = apply_change(ExpenseAnalysisConfig(), change, before, TODAY)
        assert len(config.merchantRules) == 1
        assert find(ledger([odd], **vars(config)), odd).category == "pets"

    def test_what_was_learned_survives_a_better_name(self):
        rule = ExpenseMerchantRule(merchant="bizum tienda rara", category="pets")
        bought = tx("COMPRA BIZUM TIENDA RARA 09/05/2026, X", -20)
        result = ledger([bought], merchantRules=[rule])
        assert find(result, bought).category == "pets"

    def test_no_comparison_with_days_without_data(self):
        txs = [
            tx("COMPRA EN IKEA, X", -60, date(2026, 4, 20)),
            tx("COMPRA EN IKEA, X", -100, date(2026, 5, 4)),
        ]
        whole = analysis(ledger(txs), start=date(2026, 3, 1), end=TODAY)
        assert whole.previous is None
        assert whole.by_category[0].change_pct is None
        # From April 20 to May 20, not since March
        assert whole.totals.avg_daily_consumption == round(160 / 31, 2)

    def test_the_rent_does_not_break_the_pace_of_its_budget(self):
        txs = [
            tx(
                "TRANSFERENCIA A FAVOR DE EVA SANZ CONCEPTO Casa",
                -370,
                date(2026, m, 1),
            )
            for m in (3, 4, 5)
        ]
        config = ExpenseAnalysisConfig(budgets=[ExpenseBudget("housing", 380)])
        alerts = find_insights(ledger(txs), config, "EUR", TODAY).alerts
        assert not [a for a in alerts if a.kind == InsightKind.BUDGET_PACE]
        txs.append(tx("COMPRA EN BAR LOLA, X", -180))
        config = ExpenseAnalysisConfig(budgets=[ExpenseBudget("restaurants", 200)])
        alerts = find_insights(ledger(txs), config, "EUR", TODAY).alerts
        assert [a for a in alerts if a.kind == InsightKind.BUDGET_PACE]

    def test_a_card_payment_is_never_an_own_transfer(self):
        """Banks pair by amount and day: a friend paying back the same amount
        must not turn into the user."""
        shop, back = uuid4(), uuid4()
        me = "TRANSFERENCIA A FAVOR DE Eva Sanz Gil"
        txs = [
            tx(
                "COMPRA MERCADONA CENTRO, X",
                -7.4,
                id=shop,
                transfer_pair=TransferPair(back),
            ),
            tx("From Hugo B", 7.4, id=back, transfer_pair=TransferPair(shop)),
            tx("To Hugo B", -100),
        ]
        for day in (1, 2):
            txs.append(
                tx(me, -500, date(2026, 5, day), transfer_pair=TransferPair(uuid4()))
            )
        result = ledger(txs)
        assert [find(result, t).category for t in txs[:3]] == [
            "groceries",
            "bizumReceived",
            "familyFriends",
        ]
        assert find(result, txs[3]).category == "ownTransfer"

    def test_someone_paired_once_is_not_the_user(self):
        me = "TRANSFERENCIA A FAVOR DE Eva Sanz Gil"
        txs = [
            tx(me, -500, date(2026, 5, 1), transfer_pair=TransferPair(uuid4())),
            tx(me, -500, date(2026, 5, 2), transfer_pair=TransferPair(uuid4())),
            tx("From Hugo B", 50, transfer_pair=TransferPair(uuid4())),
            tx("To Hugo B", -100),
            tx("Sanz Gil Eva", 640),
            tx("From Leo Sanz Gil", 60, transfer_pair=TransferPair(uuid4())),
            tx("To Leo Sanz Gil", -30),
        ]
        result = ledger(txs)
        assert find(result, txs[6]).category == "familyFriends"
        assert find(result, txs[3]).category == "familyFriends"
        assert find(result, txs[4]).category == "ownTransfer"

    def test_a_returned_bizum_cancels_the_one_sent(self):
        sent = tx("BIZUM A FAVOR DE ANA RUIZ CONCEPTO: Sin concepto", -20)
        back = tx("DEVOLUCION BIZUM A FAVOR DE ANA RUIZ CONCEPTO Sin concepto", 20)
        result = ledger([sent, back])
        assert {m.category for m in result.movements} == {"cancelled"}

    def test_a_bill_is_known_by_its_whole_text(self):
        bill = tx("RECIBO O2 MOVIL - TELEFONICA MOVILES ESPANA SAU Nº RECIBO 01 XX", -9)
        movement = find(ledger([bill]), bill)
        assert (movement.merchant, movement.category) == ("O2 Movil", "utilities")

    def test_a_computer_is_not_a_subscription(self):
        month, computer = tx("COMPRA APPLE.COM/BILL, X", -3), tx("Apple.com/es", -1899)
        result = ledger([month, computer])
        assert find(result, month).category == "subscriptions"
        assert find(result, computer).category == "shopping"

    def test_one_payment_covers_two_bills_and_it_is_learned(self):
        txs, matches = [], []
        for month in (3, 4, 5):
            net = tx("RECIBO DEMOFIBRA TELECOM", -30, date(2026, month, 7))
            phone = tx("RECIBO DEMO MOVIL", -20, date(2026, month, 2))
            paid = tx("BIZUM DE LEO MAS CONCEPTO Internet", 50, date(2026, month, 6))
            txs += [net, phone, paid]
            if month < 5:
                matches += [
                    ExpenseMatch(str(paid.id), str(bill.id)) for bill in (net, phone)
                ]
        result = ledger(txs, matches=matches)
        assert [find(result, t).net_amount for t in txs] == [0] * 9
        assert find(result, txs[8]).matches[0].reason == "learned"
        # Once is not a habit
        once = ledger(txs[3:], matches=matches[2:])
        reasons = {m.reason for t in txs[3:] for m in find(once, t).matches}
        assert "learned" not in reasons

    def test_adding_an_expense_keeps_the_others(self):
        net, phone = tx("RECIBO DEMOFIBRA TELECOM", -30), tx("RECIBO DEMO MOVIL", -20)
        paid = tx("BIZUM DE LEO MAS CONCEPTO Internet", 50)
        before = ledger([net, phone, paid])
        change = SpendingChange(
            matches=[
                MatchDecision(str(paid.id), str(net.id)),
                MatchDecision(str(paid.id), str(phone.id), keep_others=True),
            ]
        )
        config = apply_change(ExpenseAnalysisConfig(), change, before, TODAY)
        assert len(config.matches) == 2
        assert (
            analysis(ledger([net, phone, paid], **vars(config))).totals.reimbursed == 50
        )

    def test_money_marked_as_from_a_friend_still_gets_suggestions(self):
        shop = tx("COMPRA MERCADONA CENTRO, X", -7.4)
        paid = tx("BIZUM DE HUGO BAZ CONCEPTO Mercadona", 7.4)
        override = ExpenseCategoryOverride(str(paid.id), "bizumReceived")
        result = ledger([shop, paid], overrides=[override])
        assert [s.expense_id for s in result.suggestions] == [str(shop.id)]
        assert find(result, shop).net_amount == -7.4
        override = ExpenseCategoryOverride(str(paid.id), "otherIncome")
        assert ledger([shop, paid], overrides=[override]).suggestions == []

    def test_a_card_top_up_is_not_income(self):
        added = tx("Top-Up by *1234", 50)
        assert find(ledger([added]), added).category == "ownTransfer"

    def test_a_match_says_who_decided_it(self):
        dinner = tx("PAGO MOVIL EN BAR LOLA, X", -30)
        paid = tx("BIZUM DE ANA RUIZ CONCEPTO Sin concepto", 15)
        for by_assistant, source in ((True, "assistant"), (False, "user")):
            match = ExpenseMatch(str(paid.id), str(dinner.id), by_assistant)
            result = ledger([dinner, paid], matches=[match])
            assert find(result, paid).source == source

    def test_a_person_with_several_categories_shows_the_main_one(self):
        txs = [
            tx("BIZUM A FAVOR DE ANA RUIZ CONCEPTO: Spotify", -3.5),
            tx("BIZUM A FAVOR DE ANA RUIZ CONCEPTO: Sin concepto", -150),
        ]
        (top,) = analysis(ledger(txs)).top_merchants
        assert (top.category, top.total) == ("familyFriends", 153.5)

    def test_a_plan_that_changed_is_a_fixed_expense_again(self):
        txs = [
            tx("COMPRA CLAUDE.AI, X", -amount, date(2026, month, 5))
            for month, amount in ((2, 24.5), (3, 16), (4, 31), (5, 31))
        ]
        (charge,) = recurring_charges(ledger(txs).movements, TODAY)
        assert charge.last_amount == 31
        # It already cost that last month
        alerts = find_insights(
            ledger(txs), ExpenseAnalysisConfig(), "EUR", TODAY
        ).alerts
        assert not [a for a in alerts if a.kind == InsightKind.PRICE_RISE]

    def test_a_category_over_budget_is_warned_only_once(self):
        txs = [
            tx("COMPRA EN IKEA, X", -amount, date(2026, month, 5))
            for month, amount in ((2, 20), (3, 20), (4, 20), (5, 500))
        ]
        config = ExpenseAnalysisConfig(budgets=[ExpenseBudget("shopping", 40)])
        alerts = find_insights(ledger(txs), config, "EUR", TODAY).alerts
        about = [a.kind for a in alerts if a.category == "shopping"]
        assert InsightKind.BUDGET_EXCEEDED in about
        assert InsightKind.CATEGORY_SPIKE not in about

    def test_doubtful_income_is_reviewed(self):
        odd = tx("MONEYSEND EN PAYPAL", 120.45)
        result = review(ledger([odd]), date(2026, 5, 1), TODAY)
        assert [m.id for m in result.unmatched_received] == [str(odd.id)]

    def test_a_transfer_that_bought_a_fund_is_an_investment(self):
        out = "TRANSFERENCIA INMEDIATA A FAVOR DE Eva Sanz Gil"
        paired = tx(out, -300, date(2026, 5, 2), transfer_pair=TransferPair(uuid4()))
        sent = tx(out, -400, date(2026, 4, 1))
        other = tx(out, -80, date(2026, 4, 3))
        bought = [Purchase(date(2026, 4, 2), 410.5)]
        txs = [paired, sent, other]
        assert find(ledger(txs), sent).category == "ownTransfer"
        result = ledger(txs, purchases=bought)
        assert find(result, sent).category == "savingsInvestment"
        assert find(result, other).category == "ownTransfer"
        assert find(result, paired).category == "ownTransfer"

    def test_a_pocket_is_followed_whatever_the_case_of_its_name(self):
        moved = tx("TRANSFERENCIA A CUENTA REMUNERADA", -200, date(2026, 5, 15))
        result = ledger([moved])
        name = find(result, moved).pocket
        assert name
        anchor = ExpenseSavingsPocket(name.swapcase(), 1000, date(2026, 5, 10))
        (pocket,) = pocket_balances(result, [anchor], TODAY)
        assert pocket.balance == 1200

    @pytest.mark.parametrize(
        "today, reserve",
        [
            (date(2026, 6, 30), 300),
            # Second quarter returns are still to be filed
            (date(2026, 7, 15), 300),
            (date(2026, 7, 25), 0),
        ],
    )
    def test_taxes_of_the_quarter_are_set_aside(self, today, reserve):
        paid = tx("TRANSFERENCIA DE DEMO SL, CONCEPTO Factura 12", 1000)
        old = tx("TRANSFERENCIA DE DEMO SL, CONCEPTO Factura 9", 500, date(2026, 3, 9))
        result = ledger([paid, old])
        assert tax_reserve(result.movements, 30, today) == reserve
        for share, warned in ((0, True), (30, False)):
            config = ExpenseAnalysisConfig(taxReservePct=share)
            alerts = find_insights(result, config, "EUR", today).alerts
            kinds = {a.kind for a in alerts}
            assert (InsightKind.INVOICE_TAXES in kinds) == warned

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

    def test_planned_payments_are_not_investable(self):
        txs = [
            tx("PAGO MOVIL EN BAR LOLA, X", -1000, date(2026, m, 10))
            for m in (1, 2, 3, 4)
        ]
        overview = build_overview(
            ledger(txs),
            ExpenseAnalysisConfig(emergencyMonths=3),
            "EUR",
            TODAY,
            net_worth=4000,
            breakdown={"ACCOUNT": 4000},
            account_cash=4000,
            connections=[],
            planned=[
                PlannedPayment("Cuota", 130, date(2026, 5, 31)),
                PlannedPayment("Viaje", 900, date(2026, 12, 1)),
            ],
        )
        # An average month is 1000 and nothing was spent in this one
        assert overview.month_left == 1000
        assert overview.daily_allowance == round(1000 / 11, 2)
        # The trip is too far away
        assert [p.name for p in overview.planned_payments] == ["Cuota"]
        assert overview.investable_cash == 870

    def test_nothing_to_analyze(self):
        result = analysis(ledger([]))
        assert result.totals.savings_rate_pct is None
        assert result.recurring == [] and len(result.evolution) == 12
        assert (
            find_insights(ledger([]), ExpenseAnalysisConfig(), "EUR", TODAY).forecast
            is None
        )
