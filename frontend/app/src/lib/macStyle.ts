import { PlatformType } from "@/types"
import { getPlatformType } from "@/lib/platform"

/** Gives the page the look of macOS (mac.css) in its desktop application. */
export function initMacStyle() {
  if (getPlatformType() !== PlatformType.MAC) return
  const { classList } = document.documentElement
  classList.add("mac")

  const sync = () => classList.toggle("window-inactive", !document.hasFocus())
  window.addEventListener("focus", sync)
  window.addEventListener("blur", sync)
  sync()
}
