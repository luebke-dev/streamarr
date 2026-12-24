function fullName(user) {
  return [user.first_name, user.last_name].filter(Boolean).join(' ').trim()
}

export function getDisplayName(user, fallback = user.email) {
  return user.preferred_username || fullName(user) || fallback || ''
}

export function nameInitials(name) {
  return name
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => Array.from(part)[0])
    .join('')
    .toUpperCase()
}

export function getInitials(user) {
  if (!user) return '?'
  const name =
    fullName(user) ||
    user.preferred_username?.trim() ||
    user.username?.trim() ||
    user.email?.split('@')[0] ||
    ''
  return Array.from(nameInitials(name)).slice(0, 2).join('') || '?'
}

export function ageLimitLabel(age, t) {
  if (age == null) return t('settings.unlimitedAge')
  return age === 0 ? t('settings.allAgesOnly') : t('settings.ageLimit', { age })
}
