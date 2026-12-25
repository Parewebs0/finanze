import {
  AlertTriangle,
  BadgeEuro,
  CalendarClock,
  CopyCheck,
  Inbox,
  KeyRound,
  Repeat,
  Target,
  TrendingUp,
  Zap,
  type LucideIcon,
} from "lucide-react"
import { useI18n } from "@/i18n"
import { cn } from "@/lib/utils"
import { Sensitive } from "@/components/ui/Sensitive"
import type { ExpenseAnalysisState } from "@/hooks/useExpenseAnalysis"
import type { InsightKind, SpendingInsight } from "@/types/expenseAnalysis"
import { EmptyHint, fill, useCategoryLabel } from "./shared"

const ICONS: Record<InsightKind, LucideIcon> = {
  budgetExceeded: Target,
  budgetPace: Target,
  priceRise: TrendingUp,
  newRecurring: Repeat,
  duplicate: CopyCheck,
  unusual: Zap,
  categorySpike: TrendingUp,
  overspending: AlertTriangle,
  uncategorized: Inbox,
  pendingMatches: Inbox,
  invoiceTaxes: BadgeEuro,
  consentExpiring: KeyRound,
}

const COLORS: Record<SpendingInsight["severity"], string> = {
  high: "text-red-500",
  medium: "text-amber-500",
  info: "text-blue-500",
}

/** Alerts of the backend, worded here so they follow the language. */
export function InsightsCard({ state }: { state: ExpenseAnalysisState }) {
  const { t } = useI18n()
  const label = useCategoryLabel()
  const { overview, money } = state
  const copy = t.expenseAnalysis.insights
  if (!overview) return null
  const { forecast, alerts } = overview

  const text = (insight: SpendingInsight) => {
    // Counts and percentages are not money
    const isCount = ["pendingMatches", "uncategorized", "consentExpiring"]
    const reference = insight.reference ?? 0
    return fill(copy.kinds[insight.kind], {
      subject: insight.subject ?? "",
      category: insight.category ? label(insight.category) : "",
      amount: money.format(insight.amount ?? 0),
      reference: isCount.includes(insight.kind)
        ? Math.round(reference)
        : money.format(reference),
      day: insight.day ? money.formatDay(insight.day) : "",
    })
  }

  return (
    <div className="space-y-4">
      {forecast && (
        <div className="rounded-lg border bg-muted/30 p-3">
          <p className="flex items-center gap-2 text-sm font-medium">
            <CalendarClock className="h-4 w-4 text-primary" />
            {copy.forecast}
          </p>
          <p className="mt-1 text-2xl font-bold tabular-nums">
            <Sensitive>{money.format(forecast.expected_consumption)}</Sensitive>
          </p>
          <p className="text-xs text-muted-foreground">
            <Sensitive className="text-muted-foreground">
              {fill(copy.forecastDetail, {
                spent: money.format(forecast.spent),
                pending: money.format(forecast.pending_recurring),
                variable: money.format(forecast.expected_variable),
              })}
            </Sensitive>
          </p>
          <p
            className={cn(
              "mt-1 text-sm",
              forecast.expected_saved >= 0
                ? "text-green-600 dark:text-green-400"
                : "text-red-600 dark:text-red-400",
            )}
          >
            <Sensitive className="text-inherit">
              {fill(copy.forecastSaved, {
                amount: money.formatSigned(forecast.expected_saved),
              })}
            </Sensitive>
          </p>
        </div>
      )}
      {alerts.length === 0 ? (
        <EmptyHint>{copy.empty}</EmptyHint>
      ) : (
        <ul className="space-y-2.5">
          {alerts.slice(0, 8).map((insight, index) => {
            const Icon = ICONS[insight.kind]
            return (
              <li key={index} className="flex items-start gap-2.5 text-sm">
                <Icon
                  className={cn(
                    "mt-0.5 h-4 w-4 shrink-0",
                    COLORS[insight.severity],
                  )}
                />
                <Sensitive>{text(insight)}</Sensitive>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}
