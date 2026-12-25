import type { HeatmapPoint } from "@/types/expenseAnalysis"
import { toIsoDate } from "./dates"

/** Heatmap grid: weeks (columns) × weekdays Monday-first (rows). */
export function heatmapWeeks(
  data: HeatmapPoint[],
  year: number,
): (HeatmapPoint | null)[][] {
  const map = new Map(data.map(d => [d.date, d.spent]))
  const start = new Date(year, 0, 1)
  const offset = (start.getDay() + 6) % 7
  const weeks: (HeatmapPoint | null)[][] = []
  let week: (HeatmapPoint | null)[] = Array(offset).fill(null)
  const d = new Date(start)
  while (d.getFullYear() === year) {
    const date = toIsoDate(d)
    week.push({ date, spent: map.get(date) ?? 0 })
    if (week.length === 7) {
      weeks.push(week)
      week = []
    }
    d.setDate(d.getDate() + 1)
  }
  if (week.length) weeks.push(week)
  return weeks
}

/** Month grid (Monday first) used by the mobile calendar heatmap. */
export function monthGrid(
  data: HeatmapPoint[],
  year: number,
  month: number,
): (HeatmapPoint | null)[][] {
  const map = new Map(data.map(d => [d.date, d.spent]))
  const first = new Date(year, month, 1)
  const offset = (first.getDay() + 6) % 7
  const cells: (HeatmapPoint | null)[] = Array(offset).fill(null)
  const d = new Date(first)
  while (d.getMonth() === month) {
    const date = toIsoDate(d)
    cells.push({ date, spent: map.get(date) ?? 0 })
    d.setDate(d.getDate() + 1)
  }
  while (cells.length % 7 !== 0) cells.push(null)
  const rows: (HeatmapPoint | null)[][] = []
  for (let i = 0; i < cells.length; i += 7) rows.push(cells.slice(i, i + 7))
  return rows
}

/** Spend that gets the strongest color: the 95th percentile, so a single huge
 * day does not leave the rest of the year looking the same. */
export function heatmapCeiling(data: HeatmapPoint[]): number {
  const spent = data.map(d => d.spent).sort((a, b) => a - b)
  return Math.max(1, spent[Math.floor((spent.length - 1) * 0.95)] ?? 1)
}
