/* eslint-disable @typescript-eslint/no-require-imports */
const { execFileSync } = require("node:child_process")
const { join } = require("node:path")

/** electron-builder hook: the menu bar window goes inside the Mac application. */
module.exports = async context => {
  if (
    context?.electronPlatformName &&
    context.electronPlatformName !== "darwin"
  )
    return
  execFileSync(join(__dirname, "..", "native", "tray-panel", "build.sh"), {
    stdio: "inherit",
  })
}
