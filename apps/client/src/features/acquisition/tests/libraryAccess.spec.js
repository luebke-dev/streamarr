import { afterEach, expect, it, vi } from 'vitest'
import { effectScope, ref, nextTick } from 'vue'
import { accessAction } from '../usePlaybackAccess'
import {
  selectApproval,
  approvalParams,
  bindApproval,
  forgetApprovals,
} from 'src/features/playback/approval'
import { timeNotice } from 'src/shared/utils/libraryAccess'
import { useReadingPresence } from 'src/features/books/useReadingPresence'
const request = vi.hoisted(() => vi.fn().mockResolvedValue({}))
vi.mock('src/shared/api/client', () => ({ api: { request } }))
const t = (k) => k
afterEach(() => {
  forgetApprovals()
  vi.useRealTimers()
  vi.clearAllMocks()
})
it('uses one play control and keeps time and title approvals separate', () => {
  expect(accessAction(null, t)).toBeNull()
  for (const [reason, label] of [
    ['not_listed', 'request'],
    ['age', 'request'],
    ['outside_hours', 'outside_hours'],
    ['budget_exhausted', 'budget_exhausted'],
  ]) {
    expect(accessAction({ state: 'request', reason }, t)).toMatchObject({
      label: 'access.' + label,
      disabled: false,
    })
  }
  for (const state of ['locked', 'pending', 'active', 'starting', 'approved', 'unknown'])
    expect(accessAction({ state }, t).disabled).toBe(true)
  expect(accessAction({ state: 'approved', request_guid: 'review' }, t)).toMatchObject({
    disabled: false,
    icon: 'mdi-play',
  })
})
it('binds a one-time approval only to the exact play and subsequent seeks', () => {
  selectApproval('film', 'yes')
  expect(approvalParams('other')).toEqual({})
  bindApproval('film', { status: 'downloading' }, 'yes')
  expect(approvalParams('film')).toEqual({ access_request: 'yes' })
  bindApproval('film', { status: 'ready', session_id: 'one' }, 'yes')
  expect(approvalParams('film')).toEqual({})
  expect(approvalParams('other', 'one')).toEqual({})
  expect(approvalParams('film', 'one')).toEqual({ access_request: 'yes' })
  bindApproval('film', { session_id: 'two' }, 'yes', 'one')
  expect(approvalParams('film', 'one')).toEqual({})
  expect(approvalParams('film', 'two')).toEqual({ access_request: 'yes' })
  forgetApprovals()
  expect(approvalParams('film', 'two')).toEqual({})
})
it('expires unused selections and rejects malformed time events', () => {
  vi.useFakeTimers()
  selectApproval('film', 'yes')
  vi.advanceTimersByTime(1800001)
  expect(approvalParams('film')).toEqual({})
  expect(timeNotice({ library: 'games', remaining_seconds: -3 }, t)).toBeNull()
  expect(timeNotice({ library: 'invalid', remaining_seconds: 11 }, t)).toBeNull()
  const format = (key, values) => [key, values.library, values.time]
  expect(
    timeNotice(
      { library: 'series', remaining_seconds: 300 },
      (key, v) => (v ? format(key, v) : key),
      'de-DE',
    ).slice(0, 2),
  ).toEqual(['access.timeAlert', 'shows'])
  expect(timeNotice({ library: 'books', remaining_seconds: 0 }, t)).toBe('access.ended')
})
it('only counts a visible reader and finishes its own grant on close', async () => {
  const scope = effectScope()
  const off = vi.fn()
  const wsStore = {
    on: vi.fn(() => off),
    updatePlaybackStatus: vi.fn(),
    clearPlaybackStatus: vi.fn(),
    currentPlayback: ref({ mediaGuid: 'id' }),
  }
  const goBack = vi.fn()
  const localOnly = ref(true)
  const open = scope.run(() =>
    useReadingPresence({
      wsStore,
      status: ref('book-reading'),
      uuid: ref('id'),
      contentInfo: ref({ title: 'name' }),
      localOnly: () => localOnly.value,
      goBack,
    }),
  )
  try {
    open()
    await nextTick()
    expect(wsStore.updatePlaybackStatus).not.toHaveBeenCalled()
    localOnly.value = false
    bindApproval('id', { status: 'ready', book_only: true }, 'review')
    open()
    await nextTick()
    expect(wsStore.updatePlaybackStatus).toHaveBeenLastCalledWith(
      expect.objectContaining({ mediaGuid: 'id', isPlaying: !document.hidden }),
    )
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
    document.dispatchEvent(new Event('visibilitychange'))
    hidden.mockRestore()
    expect(wsStore.updatePlaybackStatus).toHaveBeenLastCalledWith(
      expect.objectContaining({ isPlaying: false }),
    )
    const handle = wsStore.on.mock.calls[0][1]
    handle({ command: 'stop', payload: { expected_media_guid: 'other' } })
    expect(goBack).not.toHaveBeenCalled()
    handle({ command: 'stop', payload: { expected_media_guid: 'id' } })
    expect(goBack).toHaveBeenCalledOnce()
  } finally {
    scope.stop()
  }
  expect(off).toHaveBeenCalledOnce()
  expect(request).toHaveBeenCalledWith(
    expect.objectContaining({ url: '/api/acquisition/access/review/finish', method: 'post' }),
  )
})
