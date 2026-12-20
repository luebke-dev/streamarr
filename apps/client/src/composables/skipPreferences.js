// Older clients can still save separate episode and movie preferences.
// Preserve a mixed pair until the user explicitly chooses a shared mode.
export function creditsMode(prefs) {
  return prefs.skip_credits_mode === prefs.skip_outro_mode ? prefs.skip_credits_mode : null
}

export function withCreditsMode(prefs, mode) {
  return { ...prefs, skip_credits_mode: mode, skip_outro_mode: mode }
}
