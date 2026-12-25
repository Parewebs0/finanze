import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { I18nProvider } from "@/i18n"
import en from "@/i18n/locales/en.json"
import { CushionCard } from "@/components/expenseAnalysis/CushionCard"
import { InsightsCard } from "@/components/expenseAnalysis/InsightsCard"
import { ReviewCard } from "@/components/expenseAnalysis/ReviewCard"
import type { ExpenseAnalysisState } from "@/hooks/useExpenseAnalysis"

vi.mock("@/context/DataDisplayModeContext", () => ({
  useDataDisplayMode: () => ({ mode: "NORMAL", isPrivateMode: false }),
}))

const configApi = {
  decideMatch: vi.fn().mockResolvedValue(undefined),
  rejectMatch: vi.fn().mockResolvedValue(undefined),
  recategorize: vi.fn().mockResolvedValue(undefined),
  setPocketBalance: vi.fn().mockResolvedValue(undefined),
  setEmergencyMonths: vi.fn().mockResolvedValue(undefined),
  setAssistantReview: vi.fn().mockResolvedValue(undefined),
}

const movement = (id: string, party: string, amount: number) => ({
  id,
  party,
  concept: party,
  amount,
  net_amount: amount,
  date: "2026-05-10",
  note: null,
})

const state = {
  configApi,
  config: { emergencyMonths: 3, assistantReview: false },
  money: {
    locale: "en-US",
    format: (n: number) => `€${n}`,
    formatSigned: (n: number) => `${n > 0 ? "+" : ""}€${n}`,
    formatDay: (d: string) => d,
  },
  review: {
    suggestions: [
      {
        match: { inflow_id: "in" },
        inflow: movement("in", "Ana", 20),
        expense: movement("out", "Bar Lola", -40),
      },
    ],
    merchants: [
      { name: "Xyzw", key: "xyzw", count: 2, total: 50, movement_ids: ["m1"] },
    ],
    unclear: [],
    unmatched_received: [],
  },
  overview: {
    cash: 1000,
    runway_months: 2.5,
    emergency_fund_target: 1200,
    investable_cash: 0,
    savings_pockets: [{ name: "Vault", balance: 300, is_minimum: true }],
    forecast: null,
    alerts: [
      {
        kind: "priceRise",
        severity: "medium",
        subject: "Netflix",
        amount: 15.99,
        reference: 12.99,
        movement_ids: [],
      },
      {
        kind: "pendingMatches",
        severity: "info",
        amount: 20,
        reference: 1,
        movement_ids: [],
      },
    ],
  },
} as unknown as ExpenseAnalysisState

const show = (card: React.ReactNode) =>
  render(<I18nProvider>{card}</I18nProvider>)
const copy = en.expenseAnalysis

beforeEach(() => vi.clearAllMocks())
afterEach(cleanup)

describe("ReviewCard", () => {
  it("confirms or rejects a reimbursement", () => {
    show(<ReviewCard state={state} />)
    fireEvent.click(screen.getByRole("button", { name: copy.review.accept }))
    expect(configApi.decideMatch).toHaveBeenCalledWith("in", "out")
  })

  it("rejects only that pair", () => {
    show(<ReviewCard state={state} />)
    fireEvent.click(screen.getByRole("button", { name: copy.review.reject }))
    expect(configApi.rejectMatch).toHaveBeenCalledWith("in", "out")
  })

  it("classifies a whole merchant at once", () => {
    show(<ReviewCard state={state} />)
    fireEvent.change(screen.getByRole("combobox"), {
      target: { value: "leisure" },
    })
    expect(configApi.recategorize).toHaveBeenCalledWith("m1", "leisure", true)
  })
})

describe("assistant permission", () => {
  it("is given by the user", () => {
    show(<ReviewCard state={state} />)
    fireEvent.click(screen.getByRole("checkbox"))
    expect(configApi.setAssistantReview).toHaveBeenCalledWith(true)
  })
})

describe("InsightsCard", () => {
  it("words the alerts without mixing money and counts", () => {
    show(<InsightsCard state={state} />)
    expect(
      screen.getByText("Netflix went up: €15.99, it was €12.99."),
    ).toBeInTheDocument()
    expect(
      screen.getByText("1 possible reimbursements to confirm (€20)."),
    ).toBeInTheDocument()
  })
})

describe("CushionCard", () => {
  it("says a hidden balance is a minimum and lets the user enter the real one", () => {
    show(<CushionCard state={state} />)
    expect(screen.getByText("at least €300")).toBeInTheDocument()
    fireEvent.click(
      screen.getByRole("button", { name: "Set the balance of Vault" }),
    )
    fireEvent.change(screen.getByPlaceholderText(copy.cushion.realBalance), {
      target: { value: "500" },
    })
    fireEvent.click(screen.getByRole("button", { name: copy.cushion.save }))
    expect(configApi.setPocketBalance).toHaveBeenCalledWith("Vault", 500)
  })
})
