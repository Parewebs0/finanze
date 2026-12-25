from enum import Enum


class CategoryGroup(str, Enum):
    INCOME = "income"
    EXPENSE = "expense"
    INVESTMENT = "investment"
    # Money that only changes place: own transfers, reimbursements, reversals
    NEUTRAL = "neutral"


class RuleBucketName(str, Enum):
    NEEDS = "needs"
    WANTS = "wants"
    SAVINGS = "savings"


UNCATEGORIZED = "uncategorized"
OWN_TRANSFER = "ownTransfer"
SAVINGS_INVESTMENT = "savingsInvestment"
CASH_WITHDRAWAL = "cashWithdrawal"
REIMBURSEMENT = "reimbursement"
CANCELLED = "cancelled"
SALARY = "salary"
INVOICES = "invoices"
OTHER_INCOME = "otherIncome"
BIZUM_RECEIVED = "bizumReceived"
REFUNDS = "refunds"
INTEREST = "interest"
FAMILY_FRIENDS = "familyFriends"
FEES = "fees"

INCOME_CATEGORIES = (
    SALARY,
    INVOICES,
    INTEREST,
    BIZUM_RECEIVED,
    REFUNDS,
    OTHER_INCOME,
)
CONSUMPTION_CATEGORIES = (
    "housing",
    "utilities",
    "groceries",
    "restaurants",
    "transport",
    "subscriptions",
    "leisure",
    "health",
    "shopping",
    FAMILY_FRIENDS,
    "sports",
    "travel",
    "beauty",
    "softwareAi",
    "services",
    "education",
    "pets",
    "insurance",
    "taxes",
    "debt",
    "giftsDonations",
    FEES,
    CASH_WITHDRAWAL,
    UNCATEGORIZED,
)
NEUTRAL_CATEGORIES = (OWN_TRANSFER, REIMBURSEMENT, CANCELLED)

# What can be assigned to an outgoing and to an incoming movement. The rest of
# neutral categories come from matching movements, never from an assignment
OUTFLOW_CATEGORIES = (*CONSUMPTION_CATEGORIES, SAVINGS_INVESTMENT, OWN_TRANSFER)
INFLOW_CATEGORIES = (*INCOME_CATEGORIES, OWN_TRANSFER)
ALL_CATEGORIES = (
    *INCOME_CATEGORIES,
    *CONSUMPTION_CATEGORIES,
    SAVINGS_INVESTMENT,
    *NEUTRAL_CATEGORIES,
)

NEEDS_CATEGORIES = frozenset(
    {
        "housing",
        "utilities",
        "groceries",
        "transport",
        "health",
        "insurance",
        "taxes",
        "debt",
    }
)
# Expenses usually paid by one person and split among several
SHAREABLE_CATEGORIES = frozenset(
    {
        "housing",
        "utilities",
        "groceries",
        "restaurants",
        "transport",
        "subscriptions",
        "leisure",
        "sports",
        "travel",
        "shopping",
        "giftsDonations",
        UNCATEGORIZED,
    }
)


def category_group(category: str) -> CategoryGroup:
    if category in INCOME_CATEGORIES:
        return CategoryGroup.INCOME
    if category in NEUTRAL_CATEGORIES:
        return CategoryGroup.NEUTRAL
    if category == SAVINGS_INVESTMENT:
        return CategoryGroup.INVESTMENT
    return CategoryGroup.EXPENSE


def rule_bucket(category: str) -> RuleBucketName:
    if category == SAVINGS_INVESTMENT:
        return RuleBucketName.SAVINGS
    if category in NEEDS_CATEGORIES:
        return RuleBucketName.NEEDS
    return RuleBucketName.WANTS


CATEGORY_CRITERIA: dict[str, str] = {
    SALARY: "Regular employer paycheck, bonuses included.",
    INVOICES: (
        "Payment of an invoice issued by the user as a freelancer. It may include "
        "VAT that has to be paid to the tax office."
    ),
    INTEREST: "Bank interest credited to the account.",
    BIZUM_RECEIVED: "Money from a person not matched with a shared expense.",
    REFUNDS: "Refund whose original purchase was not found.",
    OTHER_INCOME: "Any other money coming in.",
    "housing": "Rent, mortgage, community fees or home maintenance.",
    "utilities": "Electricity, gas, water, internet or phone.",
    "groceries": "Supermarkets and food shops.",
    "restaurants": "Restaurants, bars, cafes and food delivery.",
    "transport": "Fuel, public transport, taxis, parking and tolls.",
    "subscriptions": "Recurring digital services. AI tools go in softwareAi.",
    "leisure": "Cinema, concerts, games, lottery, nightlife and hobbies.",
    "health": "Pharmacy, clinics, dentist, optician or therapy.",
    "shopping": "Clothes, electronics, home goods and online stores.",
    FAMILY_FRIENDS: "Money sent to a person with no clearer purpose.",
    "sports": "Gym, clubs and sports equipment.",
    "travel": "Flights, trains between cities, hotels and trips.",
    "beauty": "Hairdresser, barber, cosmetics and aesthetics.",
    "softwareAi": "AI assistants, developer tools, hosting and software.",
    "services": "Professional services: accountant, lawyer, or a person paid for a job.",
    "education": "Courses, books, tuition and training.",
    "pets": "Vet, food and other pet expenses.",
    "insurance": "Home, car, health or life insurance premiums.",
    "taxes": "Tax office, social security, council taxes and fines.",
    "debt": "Loan installments and deferred payments.",
    "giftsDonations": "Presents and charity.",
    FEES: "Bank fees and commissions.",
    CASH_WITHDRAWAL: "Cash withdrawn. Split it when its use is known.",
    UNCATEGORIZED: "No clear fit. Prefer it when unsure.",
    SAVINGS_INVESTMENT: "Money put into funds, brokers, crypto or savings.",
    OWN_TRANSFER: "Money moved between the user's own accounts.",
    REIMBURSEMENT: "Someone paid back their part of an expense. Set by matching.",
    CANCELLED: "Payment and its reversal. Set by matching.",
}
