import type { PocketBalance } from "@/types/expenseAnalysis"
import {
  AccountType,
  type EntitiesPosition,
  ProductType,
} from "@/types/position"
import { DataSource } from "@/types"

/** Savings spaces that a bank does not share, as one more account of that bank,
 * so the totals of the summary include them. */
export function withSavingsPockets(
  data: EntitiesPosition | null,
  pockets: PocketBalance[],
  currency: string,
): EntitiesPosition | null {
  if (!data?.positions || pockets.length === 0) return data
  const positions = { ...data.positions }
  for (const pocket of pockets) {
    const id = pocket.entity_id
    const [position, ...others] = (id && positions[id]) || []
    if (!id || !position || pocket.balance <= 0) continue
    const accounts = position.products[ProductType.ACCOUNT]
    const entries =
      accounts && "entries" in accounts ? (accounts.entries as unknown[]) : []
    positions[id] = [
      {
        ...position,
        products: {
          ...position.products,
          [ProductType.ACCOUNT]: {
            ...accounts,
            entries: [
              ...entries,
              {
                id: `pocket:${pocket.name}`,
                total: pocket.balance,
                currency,
                type: AccountType.SAVINGS,
                name: pocket.name,
                source: DataSource.REAL,
              },
            ],
          },
        },
      } as typeof position,
      ...others,
    ]
  }
  return { ...data, positions }
}
