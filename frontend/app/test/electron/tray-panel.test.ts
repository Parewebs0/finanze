// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import type { Tray } from "electron"
import { TrayPanel } from "../../electron/main/tray-panel"
import {
  buildPanelModel,
  problemModel,
  type PanelData,
  type PanelModel,
} from "../../electron/main/tray-panel/model"

vi.mock("electron", () => ({ app: { isPackaged: false } }))
vi.mock("node:fs", async original => ({
  ...(await original<typeof import("node:fs")>()),
  existsSync: () => true,
}))

const totals = { income: 3000, consumption: 1500, invested: 400 }
const data = (change: Record<string, unknown> = {}) =>
  ({
    overview: {
      currency: "EUR",
      this_month: totals,
      average_month: { consumption: 2000 },
      month_left: 480,
      daily_allowance: 40,
      runway_months: 4.2,
      planned_payments: [],
      alerts: [],
      ...change,
    },
    analysis: {
      budgets: [
        { category: "sports", budget: 40, remaining: 30, pct_used: 25 },
        { category: "transport", budget: 200, remaining: 60, pct_used: 70 },
        { category: "restaurants", budget: 200, remaining: -12, pct_used: 106 },
      ],
      recurring: [
        { name: "Internet Demo", last_amount: 30, next_date: "2026-12-07" },
        { name: "Alquiler Demo", last_amount: 500, next_date: "2027-01-01" },
      ],
      data_quality: { first_movement: "2026-01-01" },
    },
    review: {
      merchants: [{ name: "Tienda Demo", total: 42.1 }],
      unclear: [],
      unmatched_received: [],
      suggestions: [],
    },
  }) as unknown as PanelData

const options = {
  locale: "es-ES",
  isPrivate: false,
  today: new Date(2026, 11, 25),
}
/** Intl separates the symbol with a non-breaking space */
const plain = (text: string | null | undefined) =>
  (text ?? "").replace(/[\u00a0\u202f]/g, " ")

describe("menu bar window figures", () => {
  it("says what can be spent each day", () => {
    const { title, hero } = buildPanelModel(data(), options)
    expect(title).toBe("Diciembre")
    expect(plain(hero?.value)).toBe("40 €")
    expect(hero?.detail).toBe("al día hasta el 31")
    expect(hero?.progress).toBe(0.75)
    expect(plain(hero?.usual)).toBe("sueles gastar 2.000 €")
  })

  it("says how much the month is over", () => {
    const { hero } = buildPanelModel(
      data({ month_left: -120, daily_allowance: 0 }),
      options,
    )
    expect(hero?.over).toBe(true)
    expect(plain(hero?.value)).toBe("120 €")
  })

  it("does not invent a normal month without history", () => {
    const { hero } = buildPanelModel(
      data({ month_left: null, average_month: null }),
      options,
    )
    expect(hero?.label).toBe("Gastado este mes")
    expect(hero?.usual).toBe("")
  })

  it("shows the budgets, the tightest first", () => {
    const { budgets } = buildPanelModel(data(), options)
    expect(budgets.map(b => [b.name, plain(b.detail), b.over])).toEqual([
      ["Restaurantes", "12 € de más", true],
      ["Transporte", "quedan 60 €", false],
      ["Deporte", "quedan 30 €", false],
    ])
  })

  it("shows the next payment and what waits for an answer", () => {
    const { rows } = buildPanelModel(
      data({ alerts: [{ kind: "invoiceTaxes" }] }),
      options,
    )
    expect(rows.map(r => [r.title, r.action])).toEqual([
      ["Alquiler Demo", null],
      ["¿Qué es Tienda Demo?", "review"],
      ["Pon tu reserva de impuestos", "cushion"],
    ])
  })

  it("shows no amount in private mode", () => {
    const model = buildPanelModel(data(), { ...options, isPrivate: true })
    const { hero, stats, budgets, rows } = model
    const values = [
      hero?.value,
      hero?.spent,
      hero?.usual,
      ...stats.map(s => s.value),
      ...budgets.map(b => b.detail),
      ...rows.map(r => r.value),
    ].join(" ")
    expect(values).not.toMatch(/\d/)
    expect(hero?.progress).toBeLessThan(0)
    expect(budgets.every(b => b.progress < 0)).toBe(true)
  })

  it("speaks every language", () => {
    for (const locale of ["en-US", "fr-FR", "it-IT", "de-DE", "pt-PT"]) {
      const text = JSON.stringify([
        buildPanelModel(data(), { ...options, locale }),
        problemModel("locked", { ...options, locale }),
      ])
      expect(text).not.toMatch(/\{\w+\}|undefined/)
    }
  })
})

describe("menu bar window", () => {
  const platform = Object.getOwnPropertyDescriptor(process, "platform")!
  const tray = {
    getBounds: () => ({ x: 900, y: 0, width: 24, height: 33 }),
  } as unknown as Tray
  let act: (action: string) => void
  let shown = false
  const native = {
    create: vi.fn((callback: (action: string) => void) => {
      act = callback
      return true
    }),
    update: vi.fn<(json: string, theme: number) => boolean>(() => true),
    show: vi.fn(() => void (shown = true)),
    hide: vi.fn(() => void (shown = false)),
    visible: () => shown,
  }
  const drawn = () => JSON.parse(native.update.mock.lastCall![0]) as PanelModel
  const onAction = vi.fn()
  const onTogglePrivacy = vi.fn()
  let status = "UNLOCKED"

  const create = () =>
    TrayPanel.create({
      appRoot: "/app",
      getApiUrl: () => "http://localhost:1/",
      onAction,
      onTogglePrivacy,
    })

  beforeEach(() => {
    vi.clearAllMocks()
    shown = false
    status = "UNLOCKED"
    Object.defineProperty(process, "platform", { value: "darwin" })
    process.getSystemVersion = () => "26.1"
    vi.spyOn(process, "dlopen").mockImplementation(module => {
      ;(module as { exports: unknown }).exports = native
    })
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init: RequestInit) => {
        const headers = init.headers as Record<string, string> | undefined
        const path = new URL(url).pathname.replace("/api/v1", "")
        if (path === "/status") return Response.json({ status })
        if (headers?.Authorization !== "Bearer token") {
          return new Response(null, { status: 401 })
        }
        const { overview, analysis, review } = data()
        return Response.json(
          {
            "/settings": { general: { defaultCurrency: "EUR" } },
            "/spending/overview": overview,
            "/spending/analysis": analysis,
            "/spending/review": review,
          }[path],
        )
      }),
    )
  })

  afterEach(() => {
    Object.defineProperty(process, "platform", platform)
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it("only exists where there is Liquid Glass", () => {
    process.getSystemVersion = () => "15.6"
    expect(create()).toBeNull()
    Object.defineProperty(process, "platform", { value: "linux" })
    expect(create()).toBeNull()
  })

  it("opens under the icon with the figures, and closes", async () => {
    const panel = create()!
    panel.setContext({ sessionToken: "token", locale: "es-ES", theme: "dark" })
    await panel.toggle(tray)
    expect(native.show).toHaveBeenCalledWith(900, 0, 24, 33)
    expect(drawn().message).toBeNull()
    expect(drawn().hero).not.toBeNull()
    await panel.toggle(tray)
    expect(native.hide).toHaveBeenCalled()
  })

  it("shows no figure when it is locked, even if it had them", async () => {
    const panel = create()!
    panel.setContext({ sessionToken: "token", locale: "es-ES" })
    await panel.toggle(tray)
    await panel.toggle(tray)
    status = "LOCKED"
    await panel.toggle(tray)
    expect(drawn().hero).toBeNull()
    expect(drawn().message?.title).toBe("Finanze está bloqueado")
  })

  it("forgets the figures when the session ends", async () => {
    const panel = create()!
    panel.setContext({ sessionToken: "token" })
    await panel.toggle(tray)
    shown = false
    panel.setContext({ sessionToken: null })
    expect(drawn().hero).toBeNull()
  })

  it("asks to unlock when the session is not valid", async () => {
    const panel = create()!
    panel.setContext({ sessionToken: "old" })
    await panel.toggle(tray)
    expect(drawn().message?.button).toBe("Unlock")
  })

  it("answers to its buttons", async () => {
    const panel = create()!
    panel.setContext({ sessionToken: "token" })
    await panel.toggle(tray)
    act("privacy")
    expect(onTogglePrivacy).toHaveBeenCalledWith(true)
    expect(drawn().hero?.value).toBe("••••")
    act("review")
    expect(onAction).toHaveBeenCalledWith("review")
    expect(shown).toBe(false)
    act("anything else")
    expect(onAction).toHaveBeenCalledTimes(1)
  })
})
