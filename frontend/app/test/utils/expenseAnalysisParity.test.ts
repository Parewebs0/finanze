import { describe, expect, it } from "vitest"
import parity from "../../../../tests/resources/expense_analysis_parity.json"
import type { AccountTx } from "@/types/transactions"
import type { ExpenseAnalysisConfig } from "@/types/expenseAnalysis"
import {
  applySplits,
  budgetStatus,
  createCategorizer,
  detectRecurring,
  monthlyEvolution,
  parseIsoDate,
  previousRange,
  rangeAggregates,
  rule503020,
  savingsRate,
  toAnalysisTxs,
  topMerchants,
} from "@/utils/expenseAnalysis"

/**
 * The backend computes the same analysis for MCP clients
 * (finanze/domain/expense_analysis.py) and is checked against this same file.
 */
describe("expense analysis parity with the backend", () => {
  const { expected } = parity
  const config = parity.config as unknown as ExpenseAnalysisConfig
  const range = { from: parity.from_date, to: parity.to_date }
  const now = parseIsoDate(parity.today)
  const raw = parity.txs.map(tx => ({
    ...tx,
    id: `00000000-0000-0000-0000-${String(tx.n).padStart(12, "0")}`,
    currency: "EUR",
    entity: { id: "bank", name: "Santander" },
  })) as unknown as AccountTx[]
  const txs = applySplits(
    toAnalysisTxs(raw, {
      targetCurrency: "EUR",
      exchangeRates: null,
      categorizer: createCategorizer(config),
    }),
    config.splits ?? [],
  ).filter(tx => !config.excluded.includes(tx.id))
  const current = rangeAggregates(txs, range)

  it("matches totals and categories", () => {
    expect(current.income).toBe(expected.income)
    expect(current.expenses).toBe(expected.expenses)
    expect(current.savingsInvestment).toBe(expected.invested)
    expect(savingsRate(current)).toBeCloseTo(expected.invested_rate_pct, 1)
    expect(
      Object.fromEntries(current.byCategory.map(c => [c.category, c.total])),
    ).toEqual(expected.by_category)
    const previous = rangeAggregates(txs, previousRange(range))
    expect(previous.income).toBe(expected.previous.income)
    expect(previous.expenses).toBe(expected.previous.expenses)
  })

  it("matches the 50/30/20 rule and budgets", () => {
    const rule = rule503020(current)
    expect({
      needs: rule.needs.value,
      wants: rule.wants.value,
      savings: rule.savings.value,
    }).toEqual(expected.rule)
    expect(
      Object.fromEntries(
        budgetStatus(txs, config.budgets, range).map(b => [
          b.category,
          { spent: b.spent, remaining: b.remaining, pct: b.pct },
        ]),
      ),
    ).toEqual(expected.budgets)
  })

  it("matches recurring charges, evolution and merchants", () => {
    const byName = (a: { concept: string }, b: { concept: string }) =>
      a.concept.localeCompare(b.concept)
    expect(
      detectRecurring(txs, 6, now)
        .items.map(r => ({
          concept: r.concept,
          category: r.category,
          avg: r.avgAmount,
          months: r.monthsSeen,
          times: r.times,
        }))
        .sort(byName),
    ).toEqual([...expected.recurring].sort(byName))
    const evolution = new Map(
      monthlyEvolution(txs, 12, now).map(p => [
        p.month,
        [p.income, p.expenses],
      ]),
    )
    for (const [month, values] of Object.entries(expected.evolution)) {
      expect(evolution.get(month)).toEqual(values)
    }
    expect(topMerchants(txs, range)[0]).toEqual(expected.top_merchant)
  })
})
