import { mount } from '@vue/test-utils'
import { defineComponent, h, nextTick, ref } from 'vue'
import { expect, it, vi } from 'vitest'
import { reportContinueCards, useContinueSelection } from '../useContinueSelection'

it('requests a server refill once when new playback overlaps a cached row', async () => {
  const song = { guid: '80ac5fc9-1015-4896-a89d-2ac0ec6baf63' }
  const album = { guid: 'a0f0393c-a8ff-4f11-8425-2fe216fb7f09' }
  const other = { guid: '9e588009-1be7-4021-9af7-e0af5c49ac38' }
  const refill = vi.fn()
  const resume = ref([])
  const sections = ref([
    { rendered_items: [{ media_item: song }, other] },
    { rendered_prefix_lists: [{ items: [album, other] }] },
    { rendered_genres: [{ items: [album, other] }] },
    { section_type: 'hero_carousel', rendered_items: [album, song] },
  ])
  const LiveRow = defineComponent({
    setup() {
      reportContinueCards(resume)
      return () => null
    },
  })
  let selected
  const wrapper = mount({
    setup() {
      selected = useContinueSelection(sections, refill)
      return () => h(LiveRow)
    },
  })
  expect(selected.value).toBe(sections.value)
  expect(refill).not.toHaveBeenCalled()

  const live = { media_item: song, music_context: album, progress_seconds: 1 }
  resume.value = [live]
  await nextTick()
  expect(refill).toHaveBeenCalledExactlyOnceWith([song.guid, album.guid])
  expect(selected.value[0].rendered_items).toEqual([other])
  expect(selected.value[1].rendered_prefix_lists[0].items).toEqual([other])
  expect(selected.value[2].rendered_genres[0].items).toEqual([other])
  expect(selected.value[3]).toBe(sections.value[3])
  expect(sections.value[0].rendered_items).toHaveLength(2)

  resume.value = [{ ...live, progress_seconds: 15 }]
  await nextTick()
  expect(refill).toHaveBeenCalledOnce()
  sections.value = [sections.value[3], { rendered_items: [other] }]
  await nextTick()
  expect(selected.value).toEqual(sections.value)
  expect(refill).toHaveBeenCalledOnce()
  wrapper.unmount()
})
