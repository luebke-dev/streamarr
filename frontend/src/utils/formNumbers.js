export function coerceNumber(value) {
  if (value === null || value === undefined || value === '') return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

export function coerceInt(value) {
  const number = coerceNumber(value)
  return number === null ? null : Math.trunc(number)
}
