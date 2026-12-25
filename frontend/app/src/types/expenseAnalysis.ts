/**
 * Spending analysis, as computed by the backend (finanze/domain/spending).
 * Nothing here is recalculated in the app, so MCP clients see the same figures.
 */

export type CategoryGroup = "income" | "expense" | "investment" | "neutral"

export type ExpenseCategoryId =
  | "salary"
  | "invoices"
  | "interest"
  | "bizumReceived"
  | "refunds"
  | "otherIncome"
  | "housing"
  | "utilities"
  | "groceries"
  | "restaurants"
  | "transport"
  | "subscriptions"
  | "leisure"
  | "health"
  | "shopping"
  | "familyFriends"
  | "sports"
  | "travel"
  | "beauty"
  | "softwareAi"
  | "services"
  | "education"
  | "pets"
  | "insurance"
  | "taxes"
  | "debt"
  | "giftsDonations"
  | "fees"
  | "cashWithdrawal"
  | "uncategorized"
  | "savingsInvestment"
  | "ownTransfer"
  | "reimbursement"
  | "cancelled"

export interface ExpenseCategory {
  id: ExpenseCategoryId
  group: CategoryGroup
  color: string
  need?: boolean
}

export interface DateRange {
  from: string
  to: string
}

export type RangePreset =
  "month" | "prevMonth" | "3m" | "6m" | "year" | "all" | "custom"

export interface PresetRange extends DateRange {
  preset: RangePreset
}

export interface MovementMatch {
  inflow_id: string
  expense_id: string
  kind: "reimbursement" | "refund" | "reversal"
  amount: number
  score: number
  reason: string
  confirmed: boolean
}

export interface SpendingMovement {
  id: string
  date: string
  period_date: string
  amount: number
  net_amount: number
  currency: string
  concept: string
  kind: string
  category: ExpenseCategoryId
  group: CategoryGroup
  source:
    | "assistant"
    | "user"
    | "match"
    | "merchant"
    | "rule"
    | "label"
    | "type"
    | "none"
  confidence: number
  entity_name?: string | null
  party?: string | null
  merchant?: string | null
  person?: string | null
  note?: string | null
  user_note?: string | null
  matches: MovementMatch[]
  excluded: boolean
  business: boolean
  parent_id?: string | null
}

export interface SpendingTotals {
  income: number
  consumption: number
  invested: number
  saved: number
  savings_rate_pct: number | null
  avg_daily_consumption: number
  reimbursed: number
}

export interface CategoryTotal {
  category: ExpenseCategoryId
  total: number
  count: number
  pct: number
  previous_total: number
  change_pct: number | null
}

export interface RuleBucket {
  value: number
  pct_of_income: number
  target_pct: number
}

export interface BudgetStatus {
  category: ExpenseCategoryId
  monthly_budget: number
  budget: number
  spent: number
  remaining: number
  pct_used: number
}

export interface RecurringCharge {
  name: string
  key: string
  category: ExpenseCategoryId
  avg_amount: number
  last_amount: number
  months_seen: number
  last_date: string
  next_date: string
}

export interface MerchantTotal {
  name: string
  category: ExpenseCategoryId
  total: number
  count: number
}

export interface MonthPoint {
  month: string
  income: number
  consumption: number
  invested: number
  saved: number
}

export interface SpendingAnalysis {
  currency: string
  totals: SpendingTotals
  previous: SpendingTotals | null
  by_category: CategoryTotal[]
  income_by_category: CategoryTotal[]
  rule_50_30_20: Record<"needs" | "wants" | "savings", RuleBucket>
  budgets: BudgetStatus[]
  recurring: RecurringCharge[]
  recurring_monthly_total: number
  top_merchants: MerchantTotal[]
  evolution: MonthPoint[]
  data_quality: {
    first_movement: string | null
    complete_since: string | null
    last_movement: string | null
    uncategorized_count: number
    uncategorized_pct: number
    pending_suggestions: number
    excluded_count: number
  }
  daily: { date: string; income: number; expenses: number }[]
  year_heatmap: Record<string, number>
}

export type InsightKind =
  | "budgetExceeded"
  | "budgetPace"
  | "priceRise"
  | "newRecurring"
  | "duplicate"
  | "unusual"
  | "categorySpike"
  | "overspending"
  | "uncategorized"
  | "pendingMatches"
  | "invoiceTaxes"
  | "consentExpiring"

export interface SpendingInsight {
  kind: InsightKind
  severity: "high" | "medium" | "info"
  subject?: string | null
  category?: ExpenseCategoryId | null
  amount?: number | null
  reference?: number | null
  day?: string | null
  movement_ids: string[]
}

export interface MonthForecast {
  month: string
  spent: number
  pending_recurring: number
  expected_variable: number
  expected_consumption: number
  expected_income: number
  expected_saved: number
  based_on_months: number
}

export interface PocketBalance {
  name: string
  balance: number
  is_minimum: boolean
  as_of: string
  entity_id?: string | null
}

export interface FinancialOverview {
  currency: string
  net_worth: number
  cash: number
  this_month: SpendingTotals
  month_left: number | null
  daily_allowance: number | null
  savings_pockets: PocketBalance[]
  average_month: MonthPoint | null
  forecast: MonthForecast | null
  runway_months: number | null
  emergency_fund_target: number | null
  investable_cash: number | null
  tax_reserve: number
  planned_payments: { name: string; amount: number; day: string | null }[]
  alerts: SpendingInsight[]
}

export interface SpendingReview {
  merchants: {
    name: string
    key: string
    count: number
    total: number
    last_date: string
    movement_ids: string[]
  }[]
  suggestions: {
    match: MovementMatch
    inflow: SpendingMovement
    expense: SpendingMovement
  }[]
  unmatched_received: SpendingMovement[]
  unclear: SpendingMovement[]
}

export interface HeatmapPoint {
  date: string
  spent: number
}

export interface ExpenseBudget {
  category: ExpenseCategoryId
  amount: number
}

export interface ExpenseSplitPart {
  id?: string
  category: ExpenseCategoryId
  amount: number
  note?: string | null
}

export interface ExpenseAnalysisConfig {
  budgets: ExpenseBudget[]
  planBudgets: ExpenseBudget[]
  planIncomes: ExpenseBudget[]
  splits: { parentId: string; parts: ExpenseSplitPart[] }[]
  context?: string | null
  emergencyMonths: number
  assistantReview: boolean
  taxReservePct: number
}

/** Partial change, see SpendingChange in the backend. */
export interface SpendingChange {
  categories?: {
    movement_id: string
    category: ExpenseCategoryId
    remember?: boolean
  }[]
  matches?: {
    inflow_id: string
    expense_id?: string
    forget?: boolean
    reject?: boolean
  }[]
  splits?: { movement_id: string; parts: ExpenseSplitPart[] }[]
  exclusions?: { movement_id: string; excluded: boolean }[]
  business?: { movement_id: string; business: boolean; remember?: boolean }[]
  budgets?: { category: ExpenseCategoryId; amount?: number; plan?: boolean }[]
  pockets?: { name: string; balance?: number }[]
  assistant_review?: boolean
  context?: string
  emergency_months?: number
  tax_reserve_pct?: number
}
