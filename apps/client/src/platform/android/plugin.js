export function nativePlugin() {
  if (typeof window === 'undefined') return null
  return window.Capacitor?.Plugins?.StreamarrPlayer ?? null
}
