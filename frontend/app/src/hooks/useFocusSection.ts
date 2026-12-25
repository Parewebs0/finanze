import { useEffect } from "react"
import { useSearchParams } from "react-router-dom"

/** Scrolls to the element whose id comes in ?focus=, once it is on the page. */
export function useFocusSection(ready: boolean) {
  const [params, setParams] = useSearchParams()
  const focus = params.get("focus")

  useEffect(() => {
    if (!ready || !focus) return
    document
      .getElementById(`section-${focus}`)
      ?.scrollIntoView({ behavior: "smooth", block: "center" })
    setParams(
      current => {
        const next = new URLSearchParams(current)
        next.delete("focus")
        return next
      },
      { replace: true },
    )
  }, [ready, focus, setParams])
}
