import { EntitySelector } from "@/components/EntitySelector"
import type { ExpenseAnalysisState } from "@/hooks/useExpenseAnalysis"
import { useI18n } from "@/i18n"

/** One connected bank, or all of them together when none is chosen. */
export function AnalysisEntitySelector({
  state,
  className,
}: {
  state: ExpenseAnalysisState
  className?: string
}) {
  const { t } = useI18n()
  if (state.analysisEntities.length === 0) return null

  return (
    <EntitySelector
      id="analysis-entity"
      entities={state.analysisEntities}
      selectedEntityIds={state.selectedEntityId ? [state.selectedEntityId] : []}
      onSelectionChange={ids => state.setSelectedEntity(ids[0] ?? null)}
      singleSelect
      placeholder={t.expenseAnalysis.source.placeholder}
      className={className}
    />
  )
}
