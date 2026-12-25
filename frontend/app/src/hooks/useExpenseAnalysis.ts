import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useNavigate, useSearchParams } from "react-router-dom"
import { useAppContext } from "@/context/AppContext"
import { useI18n } from "@/i18n"
import { useDataDisplayMode } from "@/context/DataDisplayModeContext"
import {
  categorizePayments,
  connectCategorizer,
  disconnectCategorizer,
  getCategorizerStatus,
  getFinancialOverview,
  getSpendingAnalysis,
  getSpendingConfig,
  getSpendingMovements,
  getSpendingReview,
  updateSpending,
  type CategorizerProvider,
  type CategorizerStatus,
} from "@/services/api"
import { formatCompactCurrency, formatCurrency } from "@/lib/formatters"
import { DataDisplayMode } from "@/types"
import type {
  DateRange,
  ExpenseAnalysisConfig,
  ExpenseCategoryId,
  ExpenseSplitPart,
  FinancialOverview,
  PresetRange,
  RangePreset,
  SpendingAnalysis,
  SpendingChange,
  SpendingMovement,
  SpendingReview,
} from "@/types/expenseAnalysis"
import {
  detectPreset,
  getCategory,
  isAnalysisSource,
  isCategoryId,
  isInRange,
  parseIsoDate,
  presetRange,
} from "@/utils/expenseAnalysis"

const RECURRING_MONTHS = 6
const REVIEW_MONTHS = 3
const CATEGORIZE_BATCH = 200

const EMPTY_CONFIG: ExpenseAnalysisConfig = {
  budgets: [],
  planBudgets: [],
  planIncomes: [],
  splits: [],
  context: null,
  emergencyMonths: 3,
  assistantReview: false,
  taxReservePct: 0,
}

/** Sentence case for locale dates ("martes, 1 de septiembre" → "Martes, …") */
export function capitalizeFirst(value: string): string {
  return value.charAt(0).toLocaleUpperCase() + value.slice(1)
}

/** Range persisted in the URL (?from=&to=) like Ledger's useDateRange. */
export function useAnalysisDateRange(): [
  PresetRange,
  (range: DateRange, preset?: RangePreset) => void,
] {
  const [params, setParams] = useSearchParams()
  const from = params.get("from")
  const to = params.get("to")
  const range = useMemo(() => detectPreset(from, to), [from, to])
  const setRange = useCallback(
    (next: DateRange) => {
      setParams(
        prev => {
          const p = new URLSearchParams(prev)
          p.set("from", next.from)
          p.set("to", next.to)
          return p
        },
        { replace: true },
      )
    },
    [setParams],
  )
  return [range, setRange]
}

/** Currency/privacy aware formatters shared by both views. */
export function useAnalysisMoney() {
  const { settings } = useAppContext()
  const { locale } = useI18n()
  const { mode } = useDataDisplayMode()
  const currency = settings?.general?.defaultCurrency || "EUR"
  const isPrivate = mode === DataDisplayMode.PRIVATE

  return useMemo(
    () => ({
      currency,
      locale,
      isPrivate,
      format: (n: number) => formatCurrency(n, locale, currency),
      formatSigned: (n: number) =>
        `${n > 0 ? "+" : ""}${formatCurrency(n, locale, currency)}`,
      /** For chart axes/tooltips, which can't use <Sensitive> */
      formatChart: (n: number) =>
        isPrivate ? "••••" : formatCompactCurrency(n, locale, currency),
      formatPct: (n: number, digits = 0) =>
        `${n.toLocaleString(locale, {
          minimumFractionDigits: digits,
          maximumFractionDigits: digits,
        })}%`,
      formatDay: (iso: string) =>
        parseIsoDate(iso).toLocaleDateString(locale, {
          day: "numeric",
          month: "short",
        }),
      formatLongDay: (iso: string) =>
        capitalizeFirst(
          parseIsoDate(iso).toLocaleDateString(locale, {
            weekday: "long",
            day: "numeric",
            month: "long",
          }),
        ),
      formatMonth: (yyyyMm: string) =>
        parseIsoDate(`${yyyyMm}-01`).toLocaleDateString(locale, {
          month: "short",
          year: "2-digit",
        }),
    }),
    [currency, locale, isPrivate],
  )
}

const pctDelta = (now: number, before: number): number | null =>
  before === 0 ? null : ((now - before) / Math.abs(before)) * 100

const errorMessage = (e: unknown) =>
  e instanceof Error ? e.message : String(e)

function sinceMonthsAgo(months: number): string {
  const range = presetRange("month")
  const date = parseIsoDate(range.from)
  date.setMonth(date.getMonth() - months + 1)
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-01`
}

/**
 * State of the analysis page. Every figure comes from the backend; this hook
 * only keeps the selection and asks again when something changes.
 */
export function useExpenseAnalysis() {
  const { entities } = useAppContext()
  const navigate = useNavigate()
  const money = useAnalysisMoney()
  const { currency } = money
  const [params, setParams] = useSearchParams()

  const [range, setRangeParam] = useAnalysisDateRange()
  const [selectedCategory, setSelectedCategory] =
    useState<ExpenseCategoryId | null>(null)
  /** Range picked on the chart / heatmap; overrides the picker range. */
  const [brush, setBrush] = useState<DateRange | null>(null)

  const [analysis, setAnalysis] = useState<SpendingAnalysis | null>(null)
  const [chart, setChart] = useState<SpendingAnalysis | null>(null)
  const [movements, setMovements] = useState<SpendingMovement[]>([])
  const [review, setReview] = useState<SpendingReview | null>(null)
  const [overview, setOverview] = useState<FinancialOverview | null>(null)
  const [config, setConfig] = useState<ExpenseAnalysisConfig>(EMPTY_CONFIG)
  const [version, setVersion] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const requestIdRef = useRef(0)

  const [categorizer, setCategorizer] = useState<CategorizerStatus | null>(null)
  const [categorizerBusy, setCategorizerBusy] = useState(false)
  const [categorizing, setCategorizing] = useState(false)
  const [categorizerError, setCategorizerError] = useState<string | null>(null)

  const analysisEntities = useMemo(
    () => entities.filter(isAnalysisSource),
    [entities],
  )
  const entityParam = params.get("entity")
  /** null: every bank together. */
  const selectedEntity =
    analysisEntities.find(entity => entity.id === entityParam) ?? null
  const entityId = selectedEntity?.id ?? null

  const effectiveRange: DateRange = useMemo(
    () => brush ?? { from: range.from, to: range.to },
    [brush, range.from, range.to],
  )

  const reload = useCallback(() => setVersion(v => v + 1), [])

  useEffect(() => {
    const requestId = ++requestIdRef.current
    const query = { ...effectiveRange, currency, entityId }
    const period = { from: range.from, to: range.to, currency, entityId }
    const load = async () => {
      setLoading(true)
      try {
        const [current, focused, list] = await Promise.all([
          getSpendingAnalysis(query),
          // The daily chart keeps the whole period while a part is selected
          getSpendingAnalysis({ ...period, category: selectedCategory }),
          getSpendingMovements({ ...query, category: selectedCategory }),
        ])
        if (requestId !== requestIdRef.current) return
        setAnalysis(current)
        setChart(focused)
        setMovements(list.movements)
        setError(null)
      } catch (e) {
        if (requestId === requestIdRef.current) setError(errorMessage(e))
      } finally {
        if (requestId === requestIdRef.current) setLoading(false)
      }
    }
    void load()
  }, [
    effectiveRange,
    range.from,
    range.to,
    currency,
    entityId,
    selectedCategory,
    version,
  ])

  // Not tied to the selected period
  useEffect(() => {
    let cancelled = false
    const query = {
      from: sinceMonthsAgo(REVIEW_MONTHS),
      to: presetRange("month").to,
      currency,
      entityId,
    }
    void Promise.allSettled([
      getSpendingReview(query),
      getFinancialOverview(currency),
      getSpendingConfig(),
    ]).then(([pending, picture, stored]) => {
      if (cancelled) return
      if (pending.status === "fulfilled") setReview(pending.value)
      if (picture.status === "fulfilled") setOverview(picture.value)
      if (stored.status === "fulfilled") {
        setConfig({ ...EMPTY_CONFIG, ...stored.value })
      }
    })
    return () => {
      cancelled = true
    }
  }, [currency, entityId, version])

  const change = useCallback(
    async (next: SpendingChange) => {
      try {
        const stored = await updateSpending(next)
        setConfig({ ...EMPTY_CONFIG, ...stored })
        reload()
      } catch (e) {
        setError(errorMessage(e))
      }
    },
    [reload],
  )

  const configApi = useMemo(
    () => ({
      config,
      setBudget: (category: ExpenseCategoryId, amount: number) =>
        change({ budgets: [{ category, amount }] }),
      removeBudget: (category: ExpenseCategoryId) =>
        change({ budgets: [{ category }] }),
      setPlan: (category: ExpenseCategoryId, amount: number) =>
        change({ budgets: [{ category, amount, plan: true }] }),
      removePlan: (category: ExpenseCategoryId) =>
        change({ budgets: [{ category, plan: true }] }),
      setSplit: (movementId: string, parts: ExpenseSplitPart[]) =>
        change({
          splits: [
            {
              movement_id: movementId,
              parts: parts.map(({ category, amount, note }) => ({
                category,
                amount,
                note: note || undefined,
              })),
            },
          ],
        }),
      recategorize: (
        movementId: string,
        category: ExpenseCategoryId,
        remember?: boolean,
      ) =>
        change({
          categories: [{ movement_id: movementId, category, remember }],
        }),
      setExcluded: (movementId: string, excluded: boolean) =>
        change({ exclusions: [{ movement_id: movementId, excluded }] }),
      setBusiness: (movementId: string, business: boolean) =>
        change({ business: [{ movement_id: movementId, business }] }),
      /** Without an expense: the money does not pay anything back. */
      decideMatch: (inflowId: string, expenseId?: string) =>
        change({ matches: [{ inflow_id: inflowId, expense_id: expenseId }] }),
      /** Not that expense: the money may still pay back another one. */
      rejectMatch: (inflowId: string, expenseId: string) =>
        change({
          matches: [
            { inflow_id: inflowId, expense_id: expenseId, reject: true },
          ],
        }),
      setAssistantReview: (allowed: boolean) =>
        change({ assistant_review: allowed }),
      setContext: (context: string) => change({ context }),
      setPocketBalance: (name: string, balance?: number) =>
        change({ pockets: [{ name, balance }] }),
      setEmergencyMonths: (months: number) =>
        change({ emergency_months: months }),
      setTaxReserve: (pct: number) => change({ tax_reserve_pct: pct }),
    }),
    [config, change],
  )

  // ---- figures, shaped for the views ----
  const totals = analysis?.totals
  const before = analysis?.previous
  const kpis = useMemo(
    () => ({
      income: {
        value: totals?.income ?? 0,
        delta: pctDelta(totals?.income ?? 0, before?.income ?? 0),
      },
      expenses: {
        value: totals?.consumption ?? 0,
        delta: pctDelta(totals?.consumption ?? 0, before?.consumption ?? 0),
        reimbursed: totals?.reimbursed ?? 0,
      },
      savingsRate: {
        value: totals?.savings_rate_pct ?? null,
        saved: totals?.saved ?? 0,
        invested: totals?.invested ?? 0,
      },
      avgDailySpend: {
        value: totals?.avg_daily_consumption ?? 0,
        delta: pctDelta(
          totals?.avg_daily_consumption ?? 0,
          before?.avg_daily_consumption ?? 0,
        ),
      },
    }),
    [totals, before],
  )

  const ranking = useMemo(
    () =>
      (analysis?.by_category ?? [])
        .filter(c => c.total > 0)
        .map(c => ({
          category: c.category,
          color: getCategory(c.category).color,
          value: c.total,
          count: c.count,
          pct: c.pct,
          delta: c.change_pct,
        })),
    [analysis],
  )
  const selectedRanking = selectedCategory
    ? (ranking.find(r => r.category === selectedCategory) ?? null)
    : null

  const heatmap = useMemo(
    () =>
      Object.entries(chart?.year_heatmap ?? {}).map(([date, spent]) => ({
        date,
        spent,
      })),
    [chart],
  )

  const selectedDay = brush && brush.from === brush.to ? brush.from : null

  // ---- actions ----
  const setSelectedEntity = useCallback(
    (id: string | null) => {
      setParams(
        prev => {
          const next = new URLSearchParams(prev)
          if (id) next.set("entity", id)
          else next.delete("entity")
          return next
        },
        { replace: true },
      )
      setBrush(null)
      setSelectedCategory(null)
    },
    [setParams],
  )
  const setRange = useCallback(
    (next: DateRange) => {
      setRangeParam(next)
      setBrush(null)
    },
    [setRangeParam],
  )
  const setPreset = useCallback(
    (preset: RangePreset) => {
      if (preset === "custom") return
      setRange(presetRange(preset))
    },
    [setRange],
  )
  const toggleCategory = useCallback(
    (category: ExpenseCategoryId) =>
      setSelectedCategory(c => (c === category ? null : category)),
    [],
  )
  const selectDay = useCallback(
    (day: string | null) => setBrush(day ? { from: day, to: day } : null),
    [],
  )
  const selectBrush = useCallback((a: string, b: string) => {
    setBrush(a <= b ? { from: a, to: b } : { from: b, to: a })
  }, [])
  const clearBrush = useCallback(() => setBrush(null), [])
  const clearSelection = useCallback(() => {
    setBrush(null)
    setSelectedCategory(null)
  }, [])
  const openTransactions = useCallback(
    (scope?: DateRange) => {
      const r = scope ?? effectiveRange
      const query = new URLSearchParams({ from_date: r.from, to_date: r.to })
      if (entityId) query.set("entity", entityId)
      navigate(`/transactions?${query.toString()}`)
    },
    [navigate, effectiveRange, entityId],
  )

  // ---- Jev ----
  useEffect(() => {
    getCategorizerStatus()
      .then(setCategorizer)
      .catch(e => setCategorizerError(errorMessage(e)))
  }, [])

  const connectJev = useCallback(
    async (provider: CategorizerProvider, apiKey: string) => {
      setCategorizerBusy(true)
      setCategorizerError(null)
      try {
        setCategorizer(await connectCategorizer(provider, apiKey))
      } catch (e) {
        setCategorizerError(errorMessage(e))
        throw e
      } finally {
        setCategorizerBusy(false)
      }
    },
    [],
  )

  const disconnectJev = useCallback(async () => {
    setCategorizerBusy(true)
    setCategorizerError(null)
    try {
      await disconnectCategorizer()
      setCategorizer({ connected: false, provider: null, keyHint: null })
    } catch (e) {
      setCategorizerError(errorMessage(e))
    } finally {
      setCategorizerBusy(false)
    }
  }, [])

  /** Asks Jev about what the engine could not classify, once per merchant. */
  const categorizeWithJev = useCallback(async () => {
    const pending = (review?.merchants ?? []).slice(0, CATEGORIZE_BATCH)
    if (pending.length === 0) return 0
    setCategorizing(true)
    setCategorizerError(null)
    try {
      const result = await categorizePayments(
        pending.map(m => ({
          id: m.movement_ids[0],
          concept: m.name,
          amount: -m.total / m.count,
          currency,
          date: m.last_date,
          entityName: "",
        })),
        config.context ?? undefined,
      )
      const categories = result.assignments.flatMap(item =>
        isCategoryId(item.category) && item.category !== "uncategorized"
          ? [{ movement_id: item.id, category: item.category }]
          : [],
      )
      if (categories.length > 0) await change({ categories })
      return categories.length
    } catch (e) {
      setCategorizerError(errorMessage(e))
      throw e
    } finally {
      setCategorizing(false)
    }
  }, [review, currency, config.context, change])

  return {
    // selection
    range,
    effectiveRange,
    brush,
    selectedDay,
    selectedCategory,
    selectedRanking,
    analysisEntities,
    selectedEntity,
    selectedEntityId: entityId,
    // status
    loading,
    error,
    hasAnyTransactions: Boolean(analysis?.data_quality.first_movement),
    hasConnectedSources: analysisEntities.length > 0,
    // figures
    kpis,
    totalExpenses: totals?.consumption ?? 0,
    ranking,
    daily: chart?.daily ?? [],
    heatmap,
    heatmapYear: parseIsoDate(range.to).getFullYear(),
    recurring: {
      items: analysis?.recurring ?? [],
      monthlyTotal: analysis?.recurring_monthly_total ?? 0,
    },
    recurringMonths: RECURRING_MONTHS,
    rule: analysis?.rule_50_30_20 ?? null,
    budgets: analysis?.budgets ?? [],
    evolution: analysis?.evolution ?? [],
    merchants: analysis?.top_merchants ?? [],
    selectionTxs: movements,
    dataQuality: analysis?.data_quality ?? null,
    review,
    overview,
    config,
    configApi,
    money,
    // actions
    setRange,
    setPreset,
    setSelectedEntity,
    toggleCategory,
    selectDay,
    selectBrush,
    clearBrush,
    clearSelection,
    openTransactions,
    reload,
    isInEffectiveRange: (d: string) => isInRange(d, effectiveRange),
    // Jev
    categorizer,
    categorizerBusy,
    categorizing,
    categorizerError,
    connectJev,
    disconnectJev,
    categorizeWithJev,
  }
}

export type ExpenseAnalysisState = ReturnType<typeof useExpenseAnalysis>
