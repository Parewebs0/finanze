import { useState } from "react"
import { Pencil } from "lucide-react"
import { useI18n } from "@/i18n"
import { Button } from "@/components/ui/Button"
import { Input } from "@/components/ui/Input"
import { Sensitive } from "@/components/ui/Sensitive"
import type { ExpenseAnalysisState } from "@/hooks/useExpenseAnalysis"
import type { PocketBalance } from "@/types/expenseAnalysis"
import { ProgressBar, SELECT_CLASS, fill } from "./shared"

const MONTHS = [1, 2, 3, 4, 6, 9, 12]
const TAX_SHARES = [0, 10, 15, 20, 25, 30, 35, 40, 45, 50]

function Pocket({
  pocket,
  state,
}: {
  pocket: PocketBalance
  state: ExpenseAnalysisState
}) {
  const { t } = useI18n()
  const { money, configApi } = state
  const copy = t.expenseAnalysis.cushion
  const [editing, setEditing] = useState(false)
  const [value, setValue] = useState("")
  const save = async () => {
    const balance = Number(value)
    if (value === "" || !(balance >= 0)) return
    await configApi.setPocketBalance(pocket.name, balance)
    setEditing(false)
  }
  return (
    <li className="space-y-2 text-sm">
      <div className="flex items-center gap-2">
        <span className="min-w-0 flex-1 truncate">{pocket.name}</span>
        <Sensitive className="font-semibold tabular-nums">
          {pocket.is_minimum
            ? fill(copy.atLeast, { amount: money.format(pocket.balance) })
            : money.format(pocket.balance)}
        </Sensitive>
        <Button
          size="icon"
          variant="ghost"
          className="h-7 w-7"
          aria-label={fill(copy.setBalance, { name: pocket.name })}
          title={fill(copy.setBalance, { name: pocket.name })}
          onClick={() => setEditing(e => !e)}
        >
          <Pencil className="h-3.5 w-3.5" />
        </Button>
      </div>
      {editing && (
        <form
          className="flex gap-2"
          onSubmit={e => {
            e.preventDefault()
            void save()
          }}
        >
          <Input
            type="number"
            inputMode="decimal"
            min="0"
            step="0.01"
            value={value}
            aria-label={fill(copy.setBalance, { name: pocket.name })}
            placeholder={copy.realBalance}
            onChange={e => setValue(e.target.value)}
          />
          <Button type="submit" disabled={value === ""}>
            {copy.save}
          </Button>
        </form>
      )}
      {pocket.is_minimum && !editing && (
        <p className="text-xs text-muted-foreground">{copy.minimumHint}</p>
      )}
    </li>
  )
}

/** Cash against the emergency fund the user wants. */
export function CushionCard({ state }: { state: ExpenseAnalysisState }) {
  const { t } = useI18n()
  const { overview, config, configApi, money } = state
  const copy = t.expenseAnalysis.cushion
  if (!overview) return null
  const target = overview.emergency_fund_target
  const months = MONTHS.includes(config.emergencyMonths)
    ? MONTHS
    : [...MONTHS, config.emergencyMonths].sort((a, b) => a - b)

  const shares = TAX_SHARES.includes(config.taxReservePct)
    ? TAX_SHARES
    : [...TAX_SHARES, config.taxReservePct].sort((a, b) => a - b)
  const planned = overview.planned_payments ?? []
  const own = planned.reduce(
    (left, payment) => left - payment.amount,
    overview.cash - overview.tax_reserve,
  )

  return (
    <div className="space-y-4">
      <div>
        <p className="text-2xl font-bold tabular-nums">
          <Sensitive>{money.format(overview.cash)}</Sensitive>
        </p>
        {overview.runway_months !== null && (
          <p className="text-xs text-muted-foreground">
            {fill(copy.runway, {
              months: overview.runway_months.toLocaleString(money.locale),
            })}
          </p>
        )}
      </div>
      <label className="flex items-center justify-between gap-3 text-sm">
        {copy.target}
        <select
          className={`${SELECT_CLASS} h-9 w-32 py-1`}
          value={config.emergencyMonths}
          onChange={e =>
            void configApi.setEmergencyMonths(Number(e.target.value))
          }
        >
          {months.map(n => (
            <option key={n} value={n}>
              {fill(copy.months, { n })}
            </option>
          ))}
        </select>
      </label>
      <label className="flex items-center justify-between gap-3 text-sm">
        <span>
          {copy.taxReserve}
          {overview.tax_reserve > 0 && (
            <Sensitive className="block text-xs text-muted-foreground">
              {fill(copy.taxReserved, {
                amount: money.format(overview.tax_reserve),
              })}
            </Sensitive>
          )}
        </span>
        <select
          className={`${SELECT_CLASS} h-9 w-32 py-1`}
          value={config.taxReservePct}
          onChange={e => void configApi.setTaxReserve(Number(e.target.value))}
        >
          {shares.map(n => (
            <option key={n} value={n}>
              {n} %
            </option>
          ))}
        </select>
      </label>
      {target !== null && target > 0 && (
        <div className="space-y-1.5">
          <ProgressBar pct={(own / target) * 100} color="#22c55e" />
          <p className="text-xs text-muted-foreground">
            <Sensitive className="text-muted-foreground">
              {(overview.investable_cash ?? 0) > 0
                ? fill(copy.above, {
                    amount: money.format(overview.investable_cash ?? 0),
                    target: money.format(target),
                  })
                : fill(copy.below, {
                    amount: money.format(target - own),
                    target: money.format(target),
                  })}
            </Sensitive>
          </p>
        </div>
      )}
      {planned.length > 0 && (
        <div className="border-t pt-3 text-sm">
          <p className="font-medium">{copy.planned}</p>
          <ul className="mt-1 space-y-1">
            {planned.map((payment, i) => (
              <li key={i} className="flex justify-between gap-3">
                <span className="min-w-0 truncate">
                  {payment.name}
                  {payment.day && (
                    <span className="text-muted-foreground">
                      {" · "}
                      {money.formatDay(payment.day)}
                    </span>
                  )}
                </span>
                <Sensitive>{money.format(payment.amount)}</Sensitive>
              </li>
            ))}
          </ul>
        </div>
      )}
      {overview.savings_pockets.length > 0 && (
        <ul className="space-y-3 border-t pt-3">
          {overview.savings_pockets.map(pocket => (
            <Pocket key={pocket.name} pocket={pocket} state={state} />
          ))}
        </ul>
      )}
    </div>
  )
}
