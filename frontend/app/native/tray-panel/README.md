# Menu bar window

Window that opens from the menu bar icon on macOS 26 and later, drawn with SwiftUI
and Apple's Liquid Glass (`glassEffect`). It has no dependencies.

| File | What it does |
| --- | --- |
| `Panel.swift` | Draws the window and places it under the icon |
| `bridge.c` | Exposes it to Electron through Node-API |
| `build.sh` | Compiles both into `build/tray-panel.node` (arm64 and x86_64) |

The figures come from `electron/main/tray-panel`: it asks the backend, formats
them and sends them as JSON. The window does no calculations.

`electron-builder` runs `build.sh` before packaging. Without a Mac, or with an SDK
older than macOS 26, nothing is built and the icon keeps its menu. For
development, run `native/tray-panel/build.sh` once before `pnpm dev`.
