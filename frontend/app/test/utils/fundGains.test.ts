import { describe, expect, it } from "vitest"
import { gainSinceEntry } from "@/utils/fundGains"
import { withSavingsPockets } from "@/utils/savingsPockets"
import type { EntitiesPosition } from "@/types/position"

describe("gain since the money entered a fund", () => {
  it("starts again in each transfer", () => {
    // 1000 grew to 1200 in another fund, and lost 10 in this one
    const gain = gainSinceEntry({
      shares: 100,
      price: 12,
      originalValue: 1190,
      initialInvestment: 1000,
    })
    expect(gain?.amount).toBeCloseTo(-10)
    expect(gain?.pct).toBeCloseTo(-0.83, 2)
  })

  it("is nothing new without transfers", () => {
    const fund = { shares: 3000, price: 1.0333, originalValue: 3200 }
    // Only the rounding of the price
    expect(gainSinceEntry({ ...fund, initialInvestment: 3100 })).toBeNull()
    expect(gainSinceEntry({ ...fund, initialInvestment: 0 })).toBeNull()
  })
})

describe("savings spaces in the summary", () => {
  const bank = "11111111-1111-1111-1111-111111111111"
  const data = {
    positions: {
      [bank]: [{ products: { ACCOUNT: { entries: [{ total: 50 }] } } }],
    },
  } as unknown as EntitiesPosition
  const pocket = {
    name: "Hucha Demo",
    balance: 700,
    is_minimum: false,
    as_of: "2026-05-01",
  }
  const totals = (from: EntitiesPosition | null) =>
    (
      from!.positions[bank][0].products.ACCOUNT as {
        entries: { total: number }[]
      }
    ).entries.map(account => account.total)

  it("are one more account of their bank", () => {
    const pockets = [{ ...pocket, entity_id: bank }]
    expect(totals(withSavingsPockets(data, pockets, "EUR"))).toEqual([50, 700])
    expect(totals(data)).toEqual([50])
  })

  it("are left out when their bank is not known", () => {
    expect(withSavingsPockets(data, [pocket], "EUR")).toEqual(data)
    expect(withSavingsPockets(null, [pocket], "EUR")).toBeNull()
  })
})
