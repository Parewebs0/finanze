import { useEffect, useState } from "react"
import { getFinancialOverview } from "@/services/api"
import type { PocketBalance } from "@/types/expenseAnalysis"

/** Savings spaces that the banks do not share. `refreshKey`: ask again when it
 * changes. Without an answer the summary only misses them. */
export function useSavingsPockets(
  currency: string,
  refreshKey: unknown,
): PocketBalance[] {
  const [pockets, setPockets] = useState<PocketBalance[]>([])

  useEffect(() => {
    if (!refreshKey) return
    let current = true
    getFinancialOverview(currency)
      .then(overview => {
        if (current) setPockets(overview.savings_pockets ?? [])
      })
      .catch(error => console.error("Savings spaces not available:", error))
    return () => {
      current = false
    }
  }, [currency, refreshKey])

  return pockets
}
