#!/usr/bin/env bash
# Builds the menu bar window for macOS 26 and later. Elsewhere, and without an
# SDK that has Liquid Glass, it does nothing: the application keeps its menu.
set -euo pipefail

if [ "$(uname)" != "Darwin" ]; then
  echo "[tray-panel] only for macOS, skipped"
  exit 0
fi
sdk="$(xcrun --sdk macosx --show-sdk-version 2>/dev/null || echo 0)"
if [ "${sdk%%.*}" -lt 26 ]; then
  echo "[tray-panel] needs the macOS 26 SDK (found $sdk), skipped"
  exit 0
fi

here="$(cd "$(dirname "$0")" && pwd)"
out="$here/build"
headers="$(node -p "require('node:path').resolve(process.execPath, '../../include/node')")"
if [ ! -f "$headers/node_api.h" ]; then
  echo "[tray-panel] node_api.h not found in $headers, skipped"
  exit 0
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
slices=()
for arch in arm64 x86_64; do
  target="$arch-apple-macos26.0"
  xcrun --sdk macosx swiftc -O -wmo -parse-as-library -swift-version 6 -module-name FinanzePanel \
    -target "$target" -emit-object "$here/Panel.swift" -o "$work/panel-$arch.o"
  xcrun --sdk macosx clang -O2 -Wall -target "$target" -I "$headers" \
    -c "$here/bridge.c" -o "$work/bridge-$arch.o"
  xcrun --sdk macosx swiftc -target "$target" -emit-library \
    -Xlinker -undefined -Xlinker dynamic_lookup \
    "$work/panel-$arch.o" "$work/bridge-$arch.o" -o "$work/$arch.node"
  slices+=("$work/$arch.node")
done
mkdir -p "$out"
xcrun lipo -create "${slices[@]}" -output "$out/tray-panel.node"
codesign --force --sign - "$out/tray-panel.node"
echo "[tray-panel] $out/tray-panel.node"
