// Menu bar window of Finanze, with the Liquid Glass of macOS 26 and later.
//
// It only draws: Electron computes and formats every figure and sends it as JSON
// (see electron/main/tray-panel/model.ts), and receives the name of each action.
import AppKit
import SwiftUI

// MARK: - What Electron sends

struct PanelModel: Decodable, Equatable {
  struct Hero: Decodable, Equatable {
    var label: String
    var value: String
    var detail: String
    var progress: Double
    var spent: String
    var usual: String
    var over: Bool
  }
  struct Stat: Decodable, Equatable {
    var label: String
    var value: String
  }
  struct Budget: Decodable, Equatable {
    var icon: String
    var name: String
    var detail: String
    var progress: Double
    var over: Bool
  }
  struct Row: Decodable, Equatable {
    var icon: String
    var title: String
    var subtitle: String?
    var value: String?
    var action: String?
  }
  struct Message: Decodable, Equatable {
    var icon: String
    var title: String
    var detail: String
    var button: String
  }
  struct Labels: Decodable, Equatable {
    var open: String
    var refresh: String
    var privacy: String
  }

  var title: String
  var labels: Labels
  var isPrivate: Bool
  var loading: Bool
  // Instead of the figures: locked, or nothing to show yet
  var message: Message?
  var hero: Hero?
  var stats: [Stat]
  var budgets: [Budget]
  var rows: [Row]
}

// MARK: - View

@available(macOS 26.0, *)
@Observable final class PanelState {
  var model: PanelModel?
  var visible = false
  var send: (String) -> Void = { _ in }
}

@available(macOS 26.0, *)
struct PanelView: View {
  let state: PanelState

  static let width: CGFloat = 340
  static let radius: CGFloat = 30
  static let inset: CGFloat = 10
  /// Transparent room around the glass for its own shadow
  static let margin: CGFloat = 36

  var body: some View {
    VStack(spacing: Self.inset) {
      if let model = state.model {
        header(model)
        if let message = model.message {
          MessageView(message: message) { state.send("open") }
        } else {
          if let hero = model.hero { HeroView(hero: hero, visible: state.visible) }
          if !model.stats.isEmpty { StatsView(stats: model.stats) }
          if !model.budgets.isEmpty {
            BudgetsView(budgets: model.budgets, visible: state.visible)
          }
          if !model.rows.isEmpty { RowsView(rows: model.rows, send: state.send) }
          OpenButton(title: model.labels.open) { state.send("open") }
        }
      }
    }
    .padding(Self.inset)
    .frame(width: Self.width)
    .fixedSize(horizontal: false, vertical: true)
    .glassEffect(.regular, in: .rect(cornerRadius: Self.radius))
    .padding(Self.margin)
    .animation(.smooth(duration: 0.35), value: state.model)
  }

  private func header(_ model: PanelModel) -> some View {
    HStack(spacing: 6) {
      Text(model.title).font(.headline)
      Spacer()
      if model.message == nil {
        CircleButton(
          icon: model.isPrivate ? "eye.slash" : "eye", label: model.labels.privacy
        ) { state.send("privacy") }
      }
      CircleButton(
        icon: "arrow.clockwise", label: model.labels.refresh, spinning: model.loading
      ) { state.send("refresh") }
    }
    .padding(.leading, 8)
    .padding(.top, 2)
  }
}

/// Block inside the glass. Glass over glass is hard to read, so it is only a tint.
@available(macOS 26.0, *)
private struct Block: ViewModifier {
  var padding: CGFloat = 14
  func body(content: Content) -> some View {
    content
      .padding(padding)
      .frame(maxWidth: .infinity, alignment: .leading)
      .background(
        .primary.opacity(0.055),
        in: .rect(cornerRadius: PanelView.radius - PanelView.inset))
  }
}

@available(macOS 26.0, *)
private struct Bar: View {
  var progress: Double
  var color: Color
  var height: CGFloat = 6
  var visible: Bool

  var body: some View {
    GeometryReader { area in
      Capsule().fill(.primary.opacity(0.12))
        .overlay(alignment: .leading) {
          Capsule().fill(color.gradient)
            .frame(width: visible ? max(height, area.size.width * min(1, max(0, progress))) : height)
        }
    }
    .frame(height: height)
    .animation(.spring(duration: 0.7, bounce: 0.15), value: visible)
    .accessibilityHidden(true)
  }
}

@available(macOS 26.0, *)
private struct HeroView: View {
  let hero: PanelModel.Hero
  let visible: Bool

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      Text(hero.label).font(.subheadline).foregroundStyle(.secondary)
      HStack(alignment: .firstTextBaseline, spacing: 6) {
        Text(hero.value)
          .font(.system(size: 42, weight: .semibold, design: .rounded))
          .monospacedDigit()
          .contentTransition(.numericText())
          .foregroundStyle(hero.over ? AnyShapeStyle(.red) : AnyShapeStyle(.primary))
        Text(hero.detail).font(.subheadline).foregroundStyle(.secondary)
      }
      .lineLimit(1)
      .minimumScaleFactor(0.6)
      if hero.progress >= 0 {
        Bar(
          progress: hero.progress, color: hero.over ? .red : .green, height: 8, visible: visible
        )
        .padding(.top, 8)
      }
      if !hero.usual.isEmpty {
        HStack {
          Text(hero.spent)
          Spacer()
          Text(hero.usual)
        }
        .font(.caption)
        .foregroundStyle(.secondary)
        .padding(.top, 6)
      }
    }
    .modifier(Block(padding: 16))
    .accessibilityElement(children: .combine)
  }
}

@available(macOS 26.0, *)
private struct StatsView: View {
  let stats: [PanelModel.Stat]

  var body: some View {
    HStack(alignment: .top, spacing: 8) {
      ForEach(stats, id: \.label) { stat in
        VStack(alignment: .leading, spacing: 2) {
          Text(stat.label).font(.caption).foregroundStyle(.secondary)
          Text(stat.value)
            .font(.system(.body, design: .rounded, weight: .semibold))
            .monospacedDigit()
            .contentTransition(.numericText())
        }
        .lineLimit(1)
        .minimumScaleFactor(0.75)
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
      }
    }
    .modifier(Block())
  }
}

@available(macOS 26.0, *)
private struct BudgetsView: View {
  let budgets: [PanelModel.Budget]
  let visible: Bool

  var body: some View {
    VStack(spacing: 10) {
      ForEach(budgets, id: \.name) { budget in
        VStack(spacing: 5) {
          HStack(spacing: 8) {
            Image(systemName: budget.icon).frame(width: 18).foregroundStyle(.secondary)
            Text(budget.name)
            Spacer()
            Text(budget.detail)
              .monospacedDigit()
              .foregroundStyle(budget.over ? AnyShapeStyle(.red) : AnyShapeStyle(.secondary))
          }
          .font(.callout)
          .lineLimit(1)
          if budget.progress >= 0 {
            Bar(
              progress: budget.progress, color: budget.over ? .red : .blue, height: 4,
              visible: visible)
          }
        }
        .accessibilityElement(children: .combine)
      }
    }
    .modifier(Block())
  }
}

@available(macOS 26.0, *)
private struct RowsView: View {
  let rows: [PanelModel.Row]
  let send: (String) -> Void

  var body: some View {
    VStack(spacing: 0) {
      ForEach(rows, id: \.title) { row in
        if let action = row.action {
          Button { send(action) } label: { content(row) }
            .buttonStyle(RowStyle())
        } else {
          content(row).padding(.horizontal, 10).padding(.vertical, 8)
            .accessibilityElement(children: .combine)
        }
      }
    }
    .modifier(Block(padding: 4))
  }

  private func content(_ row: PanelModel.Row) -> some View {
    HStack(spacing: 8) {
      Image(systemName: row.icon).frame(width: 18).foregroundStyle(.secondary)
      Text(row.title).lineLimit(1).truncationMode(.middle)
      if let subtitle = row.subtitle {
        Text(subtitle).foregroundStyle(.secondary).fixedSize()
      }
      Spacer(minLength: 4)
      if let value = row.value { Text(value).monospacedDigit().fixedSize() }
      if row.action != nil {
        Image(systemName: "chevron.right").font(.caption.weight(.semibold))
          .foregroundStyle(.tertiary)
      }
    }
    .font(.callout)
  }
}

@available(macOS 26.0, *)
private struct RowStyle: ButtonStyle {
  @State private var hovering = false
  func makeBody(configuration: Configuration) -> some View {
    configuration.label
      .padding(.horizontal, 10)
      .padding(.vertical, 8)
      .contentShape(.rect)
      .background(
        .primary.opacity(configuration.isPressed ? 0.14 : hovering ? 0.08 : 0),
        in: .rect(cornerRadius: PanelView.radius - PanelView.inset - 4))
      .onHover { hovering = $0 }
  }
}

@available(macOS 26.0, *)
private struct CircleButton: View {
  let icon: String
  let label: String
  var spinning = false
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      Image(systemName: icon)
        .font(.system(size: 12, weight: .semibold))
        .contentTransition(.symbolEffect(.replace))
        .symbolEffect(.rotate, options: .repeating, isActive: spinning)
        .frame(width: 28, height: 28)
        .contentShape(.circle)
    }
    .buttonStyle(CircleStyle())
    .help(label)
    .accessibilityLabel(label)
  }
}

@available(macOS 26.0, *)
private struct CircleStyle: ButtonStyle {
  @State private var hovering = false
  func makeBody(configuration: Configuration) -> some View {
    configuration.label
      .background(
        .primary.opacity(configuration.isPressed ? 0.2 : hovering ? 0.13 : 0.07), in: .circle)
      .scaleEffect(configuration.isPressed ? 0.94 : 1)
      .animation(.snappy(duration: 0.15), value: configuration.isPressed)
      .onHover { hovering = $0 }
  }
}

@available(macOS 26.0, *)
private struct OpenButton: View {
  let title: String
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      Text(title).font(.callout.weight(.medium)).frame(maxWidth: .infinity)
    }
    .buttonStyle(CapsuleStyle())
  }
}

@available(macOS 26.0, *)
private struct CapsuleStyle: ButtonStyle {
  @State private var hovering = false
  func makeBody(configuration: Configuration) -> some View {
    configuration.label
      .padding(.vertical, 10)
      .contentShape(.capsule)
      .background(
        .primary.opacity(configuration.isPressed ? 0.2 : hovering ? 0.14 : 0.08), in: .capsule)
      .onHover { hovering = $0 }
  }
}

@available(macOS 26.0, *)
private struct MessageView: View {
  let message: PanelModel.Message
  let action: () -> Void

  var body: some View {
    VStack(spacing: 6) {
      Image(systemName: message.icon).font(.system(size: 28)).foregroundStyle(.secondary)
        .padding(.bottom, 4)
      Text(message.title).font(.headline)
      Text(message.detail).font(.callout).foregroundStyle(.secondary)
        .multilineTextAlignment(.center)
        .fixedSize(horizontal: false, vertical: true)
      OpenButton(title: message.button, action: action).padding(.top, 10)
    }
    .frame(maxWidth: .infinity)
    .modifier(Block(padding: 16))
  }
}

// MARK: - Window

/// Takes the keyboard without bringing the application to the front.
private final class GlassPanel: NSPanel {
  override var canBecomeKey: Bool { true }
  override func cancelOperation(_ sender: Any?) { PanelController.hideCurrent() }
}

@available(macOS 26.0, *)
@MainActor final class PanelController {
  static var shared: PanelController?

  let state = PanelState()
  private let panel: NSPanel
  private var monitors: [Any] = []
  private var anchor: NSRect = .zero
  private var sizeObserver: NSKeyValueObservation?

  init(send: @escaping (String) -> Void) {
    panel = GlassPanel(
      contentRect: .init(x: 0, y: 0, width: PanelView.width, height: 10),
      styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
    panel.isOpaque = false
    panel.backgroundColor = .clear
    // The one of the window is a rectangle and shows at the round corners. The
    // glass has its own
    panel.hasShadow = false
    panel.level = .popUpMenu
    panel.isReleasedWhenClosed = false
    panel.hidesOnDeactivate = false
    panel.animationBehavior = .utilityWindow
    panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .ignoresCycle]

    state.send = send
    let host = NSHostingController(rootView: PanelView(state: state))
    host.sizingOptions = .preferredContentSize
    panel.contentViewController = host
    sizeObserver = host.observe(\.preferredContentSize) { [weak self] _, _ in
      MainActor.assumeIsolated { self?.place() }
    }
  }

  func update(_ model: PanelModel, dark: Bool?) {
    panel.appearance = dark.map { NSAppearance(named: $0 ? .darkAqua : .aqua)! }
    state.model = model
  }

  /// `anchor`: menu bar icon, in Electron coordinates (from the top of the main screen)
  func show(anchor: NSRect) {
    let height = NSScreen.screens.first?.frame.height ?? 0
    self.anchor = NSRect(
      x: anchor.minX, y: height - anchor.maxY, width: anchor.width, height: anchor.height)
    place()
    panel.makeKeyAndOrderFront(nil)
    state.visible = true
    watchClicks()
  }

  func hide() {
    guard panel.isVisible else { return }
    monitors.forEach(NSEvent.removeMonitor)
    monitors = []
    state.visible = false
    panel.orderOut(nil)
    state.send("hidden")
  }

  var isVisible: Bool { panel.isVisible }

  /// Under the icon, inside its screen, growing downwards
  private func place() {
    let size = panel.contentViewController?.preferredContentSize ?? panel.frame.size
    guard size.height > 0, anchor != .zero else { return }
    let center = NSPoint(x: anchor.midX, y: anchor.midY)
    let screen = NSScreen.screens.first { $0.frame.contains(center) } ?? NSScreen.main
    let area = screen?.visibleFrame ?? .zero
    let margin = PanelView.margin
    let x = min(
      max(anchor.midX - size.width / 2, area.minX + 8 - margin),
      area.maxX - 8 + margin - size.width)
    let top = anchor.minY - 6 + margin
    panel.setFrame(
      NSRect(x: x, y: top - size.height, width: size.width, height: size.height),
      display: true)
  }

  /// Like a menu, it goes away with a click anywhere else
  private func watchClicks() {
    guard monitors.isEmpty else { return }
    let clicks: NSEvent.EventTypeMask = [.leftMouseDown, .rightMouseDown, .otherMouseDown]
    if let other = NSEvent.addGlobalMonitorForEvents(matching: clicks, handler: { [weak self] _ in
      MainActor.assumeIsolated { self?.hide() }
    }) { monitors.append(other) }
    if let own = NSEvent.addLocalMonitorForEvents(matching: clicks, handler: { [weak self] event in
      MainActor.assumeIsolated {
        guard let self, event.window !== self.panel else { return }
        // The icon has its own click, which toggles the window
        if self.anchor.insetBy(dx: -2, dy: -2).contains(NSEvent.mouseLocation) { return }
        self.hide()
      }
      return event
    }) { monitors.append(own) }
  }
}

extension PanelController {
  nonisolated static func hideCurrent() {
    if #available(macOS 26.0, *) { MainActor.assumeIsolated { shared?.hide() } }
  }
}

// MARK: - Bridge (bridge.c). Electron runs its JavaScript in the main thread

public typealias ActionCallback = @Sendable @convention(c) (UnsafePointer<CChar>) -> Void

@_cdecl("panel_create")
public func panelCreate(_ callback: @escaping ActionCallback) -> Bool {
  guard #available(macOS 26.0, *), Thread.isMainThread else { return false }
  return MainActor.assumeIsolated {
    if PanelController.shared == nil {
      PanelController.shared = PanelController { action in action.withCString(callback) }
    }
    return true
  }
}

/// `theme`: 0 light, 1 dark, anything else follows the system
@_cdecl("panel_update")
public func panelUpdate(_ json: UnsafePointer<CChar>, _ theme: Int32) -> Bool {
  guard #available(macOS 26.0, *), Thread.isMainThread,
    let model = try? JSONDecoder().decode(PanelModel.self, from: Data(String(cString: json).utf8))
  else { return false }
  return MainActor.assumeIsolated {
    guard let controller = PanelController.shared else { return false }
    controller.update(model, dark: theme == 0 ? false : theme == 1 ? true : nil)
    return true
  }
}

@_cdecl("panel_show")
public func panelShow(_ x: Double, _ y: Double, _ width: Double, _ height: Double) {
  guard #available(macOS 26.0, *), Thread.isMainThread else { return }
  MainActor.assumeIsolated {
    PanelController.shared?.show(anchor: NSRect(x: x, y: y, width: width, height: height))
  }
}

@_cdecl("panel_hide")
public func panelHide() {
  guard Thread.isMainThread else { return }
  if #available(macOS 26.0, *) { MainActor.assumeIsolated { PanelController.shared?.hide() } }
}

@_cdecl("panel_visible")
public func panelVisible() -> Bool {
  guard #available(macOS 26.0, *), Thread.isMainThread else { return false }
  return MainActor.assumeIsolated { PanelController.shared?.isVisible ?? false }
}
