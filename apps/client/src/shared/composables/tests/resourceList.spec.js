import { expect, it } from 'vitest'
import { ref } from 'vue'
import { useRowFilter } from 'src/shared/composables/useResourceList'
import { coerceInt, coerceNumber } from 'src/shared/utils/formNumbers'
import { getInitials, getDisplayName } from 'src/shared/utils/userDisplay'
import { getTypeColor } from 'src/features/notifications/banner'

it('filters updated local rows and restores all rows on clear', () => {
  const rows = ref([{ name: 'ABC' }, { name: 'DEF' }])
  const { filter, filteredRows } = useRowFilter(rows)
  filter.value = 'b'
  expect(filteredRows.value).toEqual([{ name: 'ABC' }])
  rows.value = [{ name: 'DEF' }]
  expect(filteredRows.value).toEqual([])
  filter.value = null
  expect(filteredRows.value).toBe(rows.value)
})

it('preserves zero and distinguishes cleared fields from integers', () => {
  for (const value of ['', undefined, null, 'NaN', Infinity]) {
    expect(coerceInt(value)).toBeNull()
    expect(coerceNumber(value)).toBeNull()
  }
  expect(coerceNumber('0')).toBe(0)
  expect(coerceNumber('1.5')).toBe(1.5)
  expect(coerceInt('-1.5')).toBe(-1)
})

it('handles missing profile fields and unknown banner types', () => {
  expect(getDisplayName({ email: 'a@example.org' })).toBe('a@example.org')
  expect(getInitials({ first_name: 'Ada', last_name: 'Lovelace' })).toBe('AL')
  expect(getInitials({ preferred_username: 'a' })).toBe('A')
  expect(getTypeColor('error')).toBe('negative')
  expect(getTypeColor('constructor')).toBe('info')
})
