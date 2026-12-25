import type {
  CategoryGroup,
  ExpenseCategory,
  ExpenseCategoryId,
} from "@/types/expenseAnalysis"

/** Presentation of the categories defined in finanze/domain/spending. */
export const EXPENSE_CATEGORIES: ExpenseCategory[] = [
  { id: "salary", group: "income", color: "#22c55e" },
  { id: "invoices", group: "income", color: "#65a30d" },
  { id: "interest", group: "income", color: "#34d399" },
  { id: "bizumReceived", group: "income", color: "#22d3ee" },
  { id: "refunds", group: "income", color: "#2dd4bf" },
  { id: "otherIncome", group: "income", color: "#16a34a" },
  { id: "housing", group: "expense", color: "#6366f1", need: true },
  { id: "utilities", group: "expense", color: "#0ea5e9", need: true },
  { id: "groceries", group: "expense", color: "#84cc16", need: true },
  { id: "restaurants", group: "expense", color: "#f59e0b" },
  { id: "transport", group: "expense", color: "#06b6d4", need: true },
  { id: "subscriptions", group: "expense", color: "#a855f7" },
  { id: "leisure", group: "expense", color: "#ec4899" },
  { id: "health", group: "expense", color: "#ef4444", need: true },
  { id: "shopping", group: "expense", color: "#f97316" },
  { id: "familyFriends", group: "expense", color: "#14b8a6" },
  { id: "sports", group: "expense", color: "#10b981" },
  { id: "travel", group: "expense", color: "#38bdf8" },
  { id: "beauty", group: "expense", color: "#f472b6" },
  { id: "softwareAi", group: "expense", color: "#818cf8" },
  { id: "services", group: "expense", color: "#0ea5e9" },
  { id: "education", group: "expense", color: "#fbbf24" },
  { id: "pets", group: "expense", color: "#fb923c" },
  { id: "insurance", group: "expense", color: "#7dd3fc", need: true },
  { id: "taxes", group: "expense", color: "#a8a29e", need: true },
  { id: "debt", group: "expense", color: "#b91c1c", need: true },
  { id: "giftsDonations", group: "expense", color: "#e879f9" },
  { id: "fees", group: "expense", color: "#94a3b8" },
  { id: "cashWithdrawal", group: "expense", color: "#a3a3a3" },
  { id: "uncategorized", group: "expense", color: "#9ca3af" },
  { id: "savingsInvestment", group: "investment", color: "#8b5cf6" },
  { id: "ownTransfer", group: "neutral", color: "#64748b" },
  { id: "reimbursement", group: "neutral", color: "#5eead4" },
  { id: "cancelled", group: "neutral", color: "#71717a" },
]

const BY_ID = new Map(EXPENSE_CATEGORIES.map(c => [c.id, c]))

export function getCategory(id: ExpenseCategoryId): ExpenseCategory {
  return BY_ID.get(id) ?? BY_ID.get("uncategorized")!
}

export function isCategoryId(value: unknown): value is ExpenseCategoryId {
  return typeof value === "string" && BY_ID.has(value as ExpenseCategoryId)
}

export function categoriesByGroup(group: CategoryGroup): ExpenseCategory[] {
  return EXPENSE_CATEGORIES.filter(c => c.group === group)
}

/** Categories the user can choose for money going out or coming in. */
export function assignableCategories(amount: number): ExpenseCategory[] {
  return EXPENSE_CATEGORIES.filter(c =>
    amount > 0
      ? c.group === "income" || c.id === "ownTransfer"
      : c.group === "expense" ||
        c.group === "investment" ||
        c.id === "ownTransfer",
  )
}
