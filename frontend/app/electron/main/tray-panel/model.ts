import { expenseAnalysis as de } from "../../../src/i18n/locales/de.json"
import { expenseAnalysis as en } from "../../../src/i18n/locales/en.json"
import { expenseAnalysis as es } from "../../../src/i18n/locales/es.json"
import { expenseAnalysis as fr } from "../../../src/i18n/locales/fr.json"
import { expenseAnalysis as it } from "../../../src/i18n/locales/it.json"
import { expenseAnalysis as pt } from "../../../src/i18n/locales/pt.json"
import type {
  FinancialOverview,
  SpendingAnalysis,
  SpendingReview,
} from "../../../src/types/expenseAnalysis"

/** What native/tray-panel/Panel.swift draws. Everything comes formatted. */
export interface PanelModel {
  title: string
  labels: { open: string; refresh: string; privacy: string }
  isPrivate: boolean
  loading: boolean
  message: {
    icon: string
    title: string
    detail: string
    button: string
  } | null
  hero: {
    label: string
    value: string
    detail: string
    /** 0 to 1; negative hides the bar */
    progress: number
    spent: string
    usual: string
    over: boolean
  } | null
  stats: { label: string; value: string }[]
  budgets: {
    icon: string
    name: string
    detail: string
    progress: number
    over: boolean
  }[]
  rows: {
    icon: string
    title: string
    subtitle: string | null
    value: string | null
    action: PanelAction | null
  }[]
}

export type PanelAction = "open" | "review" | "cushion" | "banks"

export interface PanelData {
  overview: FinancialOverview
  analysis: SpendingAnalysis
  review: SpendingReview
}

export type PanelProblem = "locked" | "unavailable" | "empty"

export interface PanelOptions {
  locale: string
  isPrivate: boolean
  today: Date
}

const COPY: Record<string, typeof en> = {
  de: de as unknown as typeof en,
  en,
  es: es as unknown as typeof en,
  fr: fr as unknown as typeof en,
  it: it as unknown as typeof en,
  pt: pt as unknown as typeof en,
}

const HIDDEN = "••••"
const HIDE_BAR = -1
/** More would not fit in a small screen; the tightest ones go first */
const MAX_BUDGETS = 8
const MAX_NOTICES = 2

const CATEGORY_ICONS: Record<string, string> = {
  housing: "house",
  utilities: "bolt",
  groceries: "cart",
  restaurants: "fork.knife",
  transport: "car",
  subscriptions: "repeat",
  leisure: "ticket",
  health: "cross.case",
  shopping: "bag",
  familyFriends: "person.2",
  sports: "figure.run",
  travel: "airplane",
  beauty: "scissors",
  softwareAi: "sparkles",
  services: "briefcase",
  education: "book",
  pets: "pawprint",
  insurance: "shield",
  taxes: "building.columns",
  debt: "creditcard",
  giftsDonations: "gift",
}

const fill = (text: string, values: Record<string, string | number>) =>
  text.replace(/\{(\w+)\}/g, (whole, key) => String(values[key] ?? whole))

const capitalize = (text: string) =>
  text.charAt(0).toUpperCase() + text.slice(1)

const parseDay = (iso: string) => {
  const [year, month, day] = iso.slice(0, 10).split("-").map(Number)
  return new Date(year, month - 1, day)
}

function copyFor(locale: string) {
  return COPY[locale.slice(0, 2)] ?? COPY.en
}

function base({ locale, isPrivate, today }: PanelOptions): PanelModel {
  const copy = copyFor(locale).tray
  return {
    title: capitalize(today.toLocaleDateString(locale, { month: "long" })),
    labels: {
      open: copy.open,
      refresh: copy.refresh,
      privacy: isPrivate ? copy.showAmounts : copy.hideAmounts,
    },
    isPrivate,
    loading: false,
    message: null,
    hero: null,
    stats: [],
    budgets: [],
    rows: [],
  }
}

export function problemModel(
  problem: PanelProblem,
  options: PanelOptions,
): PanelModel {
  const copy = copyFor(options.locale).tray
  return {
    ...base(options),
    title: "Finanze",
    message: {
      icon: { locked: "lock", unavailable: "bolt.slash", empty: "tray" }[
        problem
      ],
      ...copy[problem],
    },
  }
}

export function buildPanelModel(
  { overview, analysis, review }: PanelData,
  options: PanelOptions,
): PanelModel {
  const { locale, isPrivate, today } = options
  const strings = copyFor(locale)
  const copy = strings.tray
  const currency = overview.currency
  const categoryName = (id: string) =>
    (strings.categories as Record<string, string>)[id] ?? id

  const money = (amount: number, digits = 0) =>
    isPrivate
      ? HIDDEN
      : new Intl.NumberFormat(locale, {
          style: "currency",
          currency,
          useGrouping: "always",
          minimumFractionDigits: digits,
          maximumFractionDigits: digits,
        } as Intl.NumberFormatOptions).format(amount)
  const bar = (progress: number) => (isPrivate ? HIDE_BAR : progress)

  const totals = overview.this_month
  const spent = totals.consumption
  const usual = overview.average_month?.consumption ?? 0
  const left = overview.month_left
  const lastDay = new Date(today.getFullYear(), today.getMonth() + 1, 0)

  let hero: PanelModel["hero"]
  if (left === null || usual <= 0) {
    // Not enough history to know what a normal month is
    hero = {
      label: copy.spentThisMonth,
      value: money(spent),
      detail: "",
      progress: HIDE_BAR,
      spent: "",
      usual: "",
      over: false,
    }
  } else {
    const over = left < 0
    hero = {
      label: over ? copy.overspent : copy.canSpend,
      value: money(over ? -left : (overview.daily_allowance ?? 0)),
      detail: over
        ? copy.overspentDetail
        : today.getDate() === lastDay.getDate()
          ? copy.today
          : fill(copy.perDay, { day: lastDay.getDate() }),
      progress: bar(spent / usual),
      spent: fill(copy.spent, { amount: money(spent) }),
      usual: fill(copy.usual, { amount: money(usual) }),
      over,
    }
  }

  const stats = [
    { label: copy.income, value: money(totals.income) },
    { label: copy.invested, value: money(totals.invested) },
  ]
  if (overview.runway_months !== null) {
    stats.push({
      label: copy.cushion,
      value: isPrivate
        ? HIDDEN
        : fill(copy.months, {
            n: overview.runway_months.toLocaleString(locale),
          }),
    })
  }

  const budgets = [...analysis.budgets]
    .filter(b => b.budget > 0)
    .sort((a, b) => b.pct_used - a.pct_used)
    .slice(0, MAX_BUDGETS)
    .map(b => ({
      icon: CATEGORY_ICONS[b.category] ?? "chart.pie",
      name: categoryName(b.category),
      detail: fill(b.remaining < 0 ? copy.budgetOver : copy.budgetLeft, {
        amount: money(Math.abs(b.remaining)),
      }),
      progress: bar(b.pct_used / 100),
      over: b.remaining < 0,
    }))

  const rows: PanelModel["rows"] = []
  const firstDay = new Date(
    today.getFullYear(),
    today.getMonth(),
    today.getDate(),
  )
  const [payment] = [
    ...analysis.recurring.map(r => ({
      name: r.name,
      amount: r.last_amount,
      day: r.next_date,
    })),
    ...overview.planned_payments.flatMap(p =>
      p.day ? [{ ...p, day: p.day }] : [],
    ),
  ]
    .filter(p => parseDay(p.day) >= firstDay)
    .sort((a, b) => a.day.localeCompare(b.day) || b.amount - a.amount)
  if (payment) {
    rows.push({
      icon: "calendar",
      title: payment.name,
      subtitle: parseDay(payment.day).toLocaleDateString(locale, {
        day: "numeric",
        month: "short",
      }),
      value: money(payment.amount, 2),
      action: null,
    })
  }

  const notices: PanelModel["rows"] = []
  const notice = (
    icon: string,
    title: string,
    action: PanelAction,
    value: string | null = null,
  ) => notices.push({ icon, title, subtitle: null, value, action })

  const expiring = overview.alerts.find(a => a.kind === "consentExpiring")
  if (expiring) {
    notice(
      "link",
      fill(copy.renewBank, { name: expiring.subject ?? "" }),
      "banks",
    )
  }
  const doubts = [
    ...review.merchants.map(m => ({ name: m.name, amount: m.total })),
    ...review.unclear.map(m => ({
      name: m.party ?? m.concept,
      amount: -m.net_amount,
    })),
    ...review.unmatched_received
      .filter(m => m.category === "otherIncome")
      .map(m => ({ name: m.party ?? m.concept, amount: m.net_amount })),
  ]
  if (doubts.length === 1) {
    notice(
      "questionmark.circle",
      fill(copy.whatIs, { name: doubts[0].name }),
      "review",
      money(doubts[0].amount, 2),
    )
  } else if (doubts.length > 1) {
    notice(
      "questionmark.circle",
      fill(copy.doubts, { n: doubts.length }),
      "review",
    )
  }
  if (overview.alerts.some(a => a.kind === "invoiceTaxes")) {
    notice("building.columns", copy.setTaxes, "cushion")
  }
  if (review.suggestions.length > 0) {
    notice(
      "arrow.uturn.left.circle",
      fill(copy.reimbursements, { n: review.suggestions.length }),
      "review",
    )
  }
  rows.push(...notices.slice(0, MAX_NOTICES))

  return { ...base(options), hero, stats, budgets, rows }
}
