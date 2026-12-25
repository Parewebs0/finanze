import { app, type Tray } from "electron"
import { existsSync } from "node:fs"
import { join } from "node:path"
import type { TrayContext } from "../../types"
import {
  buildPanelModel,
  problemModel,
  type PanelAction,
  type PanelData,
  type PanelModel,
  type PanelProblem,
} from "./model"

/** Module built from native/tray-panel */
interface NativePanel {
  create(onAction: (action: string) => void): boolean
  update(json: string, theme: number): boolean
  show(x: number, y: number, width: number, height: number): void
  hide(): void
  visible(): boolean
}

interface TrayPanelConfig {
  appRoot: string
  getApiUrl: () => string
  onAction: (action: PanelAction) => void
  onTogglePrivacy: (isPrivate: boolean) => void
}

const MODULE = "tray-panel.node"
/** First macOS version with Liquid Glass */
const MIN_MACOS = 26
const REQUEST_TIMEOUT_MS = 10_000
/** Better a short wait than opening with old figures */
const OPENING_WAIT_MS = 350
const THEMES: Record<TrayContext["theme"], number> = {
  light: 0,
  dark: 1,
  system: -1,
}

class SessionRequired extends Error {}

function loadNative(appRoot: string): NativePanel | null {
  if (
    process.platform !== "darwin" ||
    Number.parseInt(process.getSystemVersion(), 10) < MIN_MACOS
  ) {
    return null
  }
  const path = app.isPackaged
    ? join(process.resourcesPath, MODULE)
    : join(appRoot, "native", "tray-panel", "build", MODULE)
  if (!existsSync(path)) return null
  try {
    const loaded = { exports: {} as NativePanel }
    process.dlopen(loaded, path)
    return loaded.exports
  } catch (error) {
    console.error("Failed to load the menu bar window:", error)
    return null
  }
}

/** Window of the menu bar icon. It needs macOS 26; elsewhere there is only the
 * menu. The session of the main window is shared with it, only in memory. */
export class TrayPanel {
  private context: TrayContext = {
    sessionToken: null,
    locale: "en-US",
    theme: "system",
    isPrivate: false,
  }
  private data: PanelData | null = null
  private problem: PanelProblem | null = null
  private loading = false
  /** Answers of an older request, or session, are ignored */
  private request = 0

  private constructor(
    private readonly native: NativePanel,
    private readonly config: TrayPanelConfig,
  ) {}

  static create(config: TrayPanelConfig): TrayPanel | null {
    const native = loadNative(config.appRoot)
    if (!native) return null
    const panel = new TrayPanel(native, config)
    return native.create(action => panel.handle(action)) ? panel : null
  }

  setContext(change: Partial<TrayContext>): void {
    const session = this.context.sessionToken
    this.context = { ...this.context, ...change }
    if (this.context.sessionToken !== session) {
      this.data = null
      this.request++
      if (this.native.visible()) void this.refresh()
    }
    this.draw()
  }

  async toggle(tray: Tray): Promise<void> {
    if (this.native.visible()) {
      this.native.hide()
      return
    }
    await Promise.race([
      this.refresh(),
      new Promise(resolve => setTimeout(resolve, OPENING_WAIT_MS)),
    ])
    const { x, y, width, height } = tray.getBounds()
    this.native.show(x, y, width, height)
  }

  private handle(action: string): void {
    switch (action) {
      case "refresh":
        void this.refresh()
        break
      case "privacy":
        this.setContext({ isPrivate: !this.context.isPrivate })
        this.config.onTogglePrivacy(this.context.isPrivate)
        break
      case "open":
      case "review":
      case "cushion":
      case "banks":
        this.native.hide()
        this.config.onAction(action)
        break
    }
  }

  private draw(): void {
    const options = { ...this.context, today: new Date() }
    let model: PanelModel
    if (this.problem || !this.data) {
      model = problemModel(this.problem ?? "unavailable", options)
    } else {
      model = buildPanelModel(this.data, options)
    }
    this.native.update(
      JSON.stringify({ ...model, loading: this.loading }),
      THEMES[this.context.theme] ?? THEMES.system,
    )
  }

  private async refresh(): Promise<void> {
    const request = ++this.request
    this.loading = true
    if (this.data) this.draw()
    let data: PanelData | null = null
    let problem: PanelProblem | null = null
    try {
      data = await this.load()
      if (!data) problem = "locked"
      else if (!data.analysis.data_quality.first_movement) problem = "empty"
    } catch (error) {
      problem = error instanceof SessionRequired ? "locked" : "unavailable"
      if (problem === "unavailable") {
        console.error("Failed to load the menu bar window figures:", error)
      }
    }
    if (request !== this.request) return
    this.loading = false
    this.data = data
    this.problem = problem
    this.draw()
  }

  /** null when the application is locked */
  private async load(): Promise<PanelData | null> {
    const { status } = await this.get<{ status: string }>("/status")
    if (status !== "UNLOCKED" || !this.context.sessionToken) return null
    const settings = await this.get<{
      general?: { defaultCurrency?: string }
    }>("/settings")
    const currency = settings.general?.defaultCurrency ?? "EUR"
    const today = new Date()
    const from = new Date(today.getFullYear(), today.getMonth() - 3, 1)
    const iso = (day: Date) =>
      [day.getFullYear(), day.getMonth() + 1, day.getDate()]
        .map(n => String(n).padStart(2, "0"))
        .join("-")
    const [overview, analysis, review] = await Promise.all([
      this.get<PanelData["overview"]>(
        `/spending/overview?currency=${currency}`,
      ),
      this.get<PanelData["analysis"]>(
        `/spending/analysis?currency=${currency}`,
      ),
      this.get<PanelData["review"]>(
        `/spending/review?currency=${currency}&from_date=${iso(from)}&to_date=${iso(today)}`,
      ),
    ])
    return { overview, analysis, review }
  }

  private async get<T>(path: string): Promise<T> {
    const { sessionToken } = this.context
    const response = await fetch(
      `${this.config.getApiUrl().replace(/\/+$/, "")}/api/v1${path}`,
      {
        headers: sessionToken
          ? { Authorization: `Bearer ${sessionToken}` }
          : undefined,
        signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
      },
    )
    if (response.status === 401) throw new SessionRequired()
    if (!response.ok) throw new Error(`${path}: HTTP ${response.status}`)
    return (await response.json()) as T
  }
}
