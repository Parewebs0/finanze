import type { StockFundPosition } from "@/utils/financialDataUtils"

export interface Gain {
  amount: number
  pct: number
}

type FundCost = Pick<
  StockFundPosition,
  "shares" | "price" | "originalValue" | "initialInvestment"
>

/**
 * Gain since the money entered this fund, in the currency of the fund.
 *
 * The invested amount follows the money through its transfers between funds, as
 * taxes do, while the average price starts again in each one. Without transfers
 * both say the same and there is nothing else to show: null.
 */
export function gainSinceEntry(fund: FundCost): Gain | null {
  const cost = (fund.shares || 0) * (fund.price || 0)
  const original = fund.initialInvestment || 0
  if (cost <= 0 || original <= 0) return null
  // Prices are rounded, so a tiny difference means nothing
  if (Math.abs(cost - original) <= Math.max(0.5, original * 0.0005)) return null
  const amount = fund.originalValue - cost
  return { amount, pct: (amount / cost) * 100 }
}
