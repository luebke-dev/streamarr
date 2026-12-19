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
    .map((part) => part[0])
    .join('')
    .toUpperCase()
}

export function getInitials(user) {
  return (
    nameInitials(fullName(user)) ||
    (user.email?.[0] || user.preferred_username?.[0] || '').toUpperCase()
  )
}
