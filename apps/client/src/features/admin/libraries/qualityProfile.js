// The last enabled rung has the highest rank. Always show the same target
// that will be saved if an admin disables the old cutoff.
export function qualityTarget({ items = [], cutoff }) {
  const allowed = items.filter((item) => item.allowed)
  const target = allowed.some((item) => item.id === cutoff) ? cutoff : (allowed.at(-1)?.id ?? null)
  return { allowed, target }
}

export function completeProfile(profile, qualities) {
  const items = [...(profile.items ?? [])]
  const known = new Set(items.map((item) => item.id))
  for (const { id } of qualities) {
    if (!known.has(id)) items.push({ id, allowed: false })
  }
  return { ...profile, items, formats: profile.formats || [] }
}
