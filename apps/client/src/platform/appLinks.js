// Capacitor exposes the same app URL listener on Android and iOS.
export function appLinks() {
  return globalThis.window?.Capacitor?.Plugins?.App
}
