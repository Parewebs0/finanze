import { useState } from "react"
import { ArrowRight, Check, X } from "lucide-react"
import { useI18n } from "@/i18n"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/Button"
import { Sensitive } from "@/components/ui/Sensitive"
import type { ExpenseAnalysisState } from "@/hooks/useExpenseAnalysis"
import type { ExpenseCategoryId } from "@/types/expenseAnalysis"
import { assignableCategories } from "@/utils/expenseAnalysis"
import { EmptyHint, SELECT_CLASS, fill, useCategoryLabel } from "./shared"

const VISIBLE = 6

/** What the engine was not sure about: one decision per merchant or payment. */
export function ReviewCard({ state }: { state: ExpenseAnalysisState }) {
  const { t } = useI18n()
  const label = useCategoryLabel()
  const { review, money, configApi } = state
  const copy = t.expenseAnalysis.review
  const [busy, setBusy] = useState(false)
  const [showAll, setShowAll] = useState(false)
  if (!review) return null

  const run = async (action: () => Promise<void>) => {
    setBusy(true)
    try {
      await action()
    } finally {
      setBusy(false)
    }
  }

  const { suggestions, merchants, unclear, unmatched_received } = review
  const payments = [
    ...merchants.map(m => ({
      id: m.movement_ids[0],
      name: m.name,
      detail: fill(t.expenseAnalysis.ranking.times, { n: m.count }),
      total: m.total,
      remember: true,
      sign: -1,
    })),
    ...unclear.map(m => ({
      id: m.id,
      name: m.party ?? m.concept,
      detail: money.formatDay(m.date),
      total: -m.net_amount,
      remember: false,
      sign: -1,
    })),
    // Money from friends is handled above; this one may not be income at all
    ...unmatched_received
      .filter(m => m.category === "otherIncome")
      .map(m => ({
        id: m.id,
        name: m.party ?? m.concept,
        detail: money.formatDay(m.date),
        total: m.net_amount,
        remember: false,
        sign: 1,
      })),
  ]
  const assistant = (
    <label className="flex items-start gap-2 rounded-md border bg-muted/30 p-3 text-sm">
      <input
        type="checkbox"
        className="mt-1"
        checked={state.config.assistantReview}
        onChange={e =>
          void run(() => configApi.setAssistantReview(e.target.checked))
        }
      />
      <span>
        {copy.assistant}
        <span className="block text-xs text-muted-foreground">
          {copy.assistantHint}
        </span>
      </span>
    </label>
  )
  if (suggestions.length === 0 && payments.length === 0) {
    return (
      <div className="space-y-4">
        {assistant}
        <EmptyHint icon={Check}>{copy.empty}</EmptyHint>
      </div>
    )
  }
  const visible = showAll ? payments : payments.slice(0, VISIBLE)

  return (
    <div className={cn("space-y-5", busy && "pointer-events-none opacity-60")}>
      {assistant}
      {suggestions.length > 0 && (
        <section>
          <h4 className="mb-2 text-sm font-semibold">{copy.matches}</h4>
          <ul className="space-y-2">
            {suggestions.slice(0, VISIBLE).map(({ match, inflow, expense }) => (
              <li
                key={match.inflow_id}
                className="flex items-center gap-3 rounded-md border bg-muted/30 px-3 py-2 text-sm"
              >
                <div className="min-w-0 flex-1">
                  <p className="flex items-center gap-1.5 truncate font-medium">
                    <span className="truncate">
                      {inflow.party ?? inflow.concept}
                    </span>
                    <Sensitive className="shrink-0 text-green-600 dark:text-green-400">
                      {money.formatSigned(inflow.amount)}
                    </Sensitive>
                    <ArrowRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                    <span className="truncate">
                      {expense.party ?? expense.concept}
                    </span>
                    <Sensitive className="shrink-0">
                      {money.format(expense.amount)}
                    </Sensitive>
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {money.formatDay(expense.date)}
                    {inflow.note && ` · «${inflow.note}»`}
                  </p>
                </div>
                <Button
                  size="icon"
                  variant="outline"
                  className="h-8 w-8 shrink-0"
                  aria-label={copy.accept}
                  title={copy.accept}
                  onClick={() =>
                    void run(() => configApi.decideMatch(inflow.id, expense.id))
                  }
                >
                  <Check className="h-4 w-4" />
                </Button>
                <Button
                  size="icon"
                  variant="ghost"
                  className="h-8 w-8 shrink-0"
                  aria-label={copy.reject}
                  title={copy.reject}
                  onClick={() =>
                    void run(() => configApi.rejectMatch(inflow.id, expense.id))
                  }
                >
                  <X className="h-4 w-4" />
                </Button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {payments.length > 0 && (
        <section>
          <h4 className="text-sm font-semibold">{copy.categorize}</h4>
          <p className="mb-2 text-xs text-muted-foreground">
            {copy.categorizeHint}
          </p>
          <ul className="divide-y divide-border">
            {visible.map(payment => (
              <li key={payment.id} className="flex items-center gap-3 py-2">
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium">{payment.name}</p>
                  <p className="text-xs text-muted-foreground">
                    <Sensitive className="text-muted-foreground">
                      {payment.sign > 0
                        ? money.formatSigned(payment.total)
                        : money.format(payment.total)}
                    </Sensitive>{" "}
                    · {payment.detail}
                  </p>
                </div>
                <select
                  aria-label={`${t.expenseAnalysis.movements.changeCategory}: ${payment.name}`}
                  value=""
                  className={cn(SELECT_CLASS, "h-9 w-40 shrink-0 py-1")}
                  onChange={e =>
                    void run(() =>
                      configApi.recategorize(
                        payment.id,
                        e.target.value as ExpenseCategoryId,
                        payment.remember,
                      ),
                    )
                  }
                >
                  <option value="">{copy.choose}</option>
                  {assignableCategories(payment.sign)
                    .filter(c => c.id !== "uncategorized")
                    .map(c => (
                      <option key={c.id} value={c.id}>
                        {label(c.id)}
                      </option>
                    ))}
                </select>
              </li>
            ))}
          </ul>
          {payments.length > VISIBLE && (
            <button
              type="button"
              className="w-full py-2 text-center text-sm font-medium text-primary hover:underline"
              onClick={() => setShowAll(v => !v)}
            >
              {showAll
                ? copy.showLess
                : fill(t.expenseAnalysis.movements.showAll, {
                    n: payments.length,
                  })}
            </button>
          )}
        </section>
      )}
    </div>
  )
}
