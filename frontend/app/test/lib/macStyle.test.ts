import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { initMacStyle } from "@/lib/macStyle"
import { PlatformType } from "@/types"

const platform = vi.hoisted(() => ({ type: "mac" }))
vi.mock("@/lib/platform", () => ({ getPlatformType: () => platform.type }))

const { classList } = document.documentElement

describe("macOS look", () => {
  beforeEach(() => {
    platform.type = PlatformType.MAC
  })
  afterEach(() => {
    classList.remove("mac", "window-inactive")
    vi.restoreAllMocks()
  })

  it("is only for the desktop application on macOS", () => {
    platform.type = PlatformType.WINDOWS
    initMacStyle()
    expect(classList.contains("mac")).toBe(false)
  })

  it("knows when the window is not the active one", () => {
    const focused = vi.spyOn(document, "hasFocus").mockReturnValue(true)
    initMacStyle()
    expect(classList.contains("mac")).toBe(true)
    expect(classList.contains("window-inactive")).toBe(false)
    focused.mockReturnValue(false)
    window.dispatchEvent(new Event("blur"))
    expect(classList.contains("window-inactive")).toBe(true)
  })
})
