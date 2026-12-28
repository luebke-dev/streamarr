<template>
  <div class="book-reader" :style="{ '--reader-bg': palettes[theme].bg }">
    <header class="book-toolbar">
      <q-btn
        flat
        round
        icon="mdi-arrow-left"
        :aria-label="$t('bookReader.back')"
        @click="$emit('back')"
      />
      <span class="ellipsis">{{ bookTitle || fileName }}</span>
      <template v-if="format === 'epub'">
        <select
          v-if="chapters.length"
          :aria-label="$t('bookReader.chapters')"
          @change="jump($event.target)"
        >
          <option value="">{{ $t('bookReader.chapters') }}</option>
          <option v-for="(chapter, i) in chapters" :key="i" :value="i">{{ chapter.label }}</option>
        </select>
      </template>
      <template v-if="readable">
        <q-btn
          flat
          round
          icon="mdi-bookmark-outline"
          :aria-label="$t('bookReader.marks')"
          @click="panel = panel === 'marks' ? '' : 'marks'"
        />
        <q-btn
          flat
          round
          icon="mdi-format-font"
          :aria-label="$t('bookReader.appearance')"
          @click="panel = panel === 'style' ? '' : 'style'"
        />
        <div v-if="panel" class="reader-panel">
          <template v-if="panel === 'marks'">
            <q-btn
              flat
              no-caps
              icon="mdi-bookmark-plus-outline"
              :disable="!position || marks.some((m) => m.position === position)"
              :label="$t('bookReader.add')"
              @click="addMark"
            />
            <div v-for="(mark, i) in marks" :key="mark.position" class="row no-wrap">
              <q-btn flat no-caps class="col" :label="mark.label" @click="goMark(mark)" />
              <q-btn
                flat
                round
                icon="mdi-delete-outline"
                :aria-label="$t('bookReader.remove')"
                @click="removeMark(i)"
              />
            </div>
          </template>
          <template v-else>
            <div class="row items-center justify-between">
              <q-btn
                flat
                round
                icon="mdi-format-font-size-decrease"
                :aria-label="$t('bookReader.smaller')"
                :disable="fontSize <= 75"
                @click="resize(-25)"
              />
              <span>{{ fontSize }}%</span>
              <q-btn
                flat
                round
                icon="mdi-format-font-size-increase"
                :aria-label="$t('bookReader.larger')"
                :disable="fontSize >= maxSize"
                @click="resize(25)"
              />
            </div>
            <template v-if="format === 'epub'">
              <div class="row">
                <q-btn
                  v-for="(colors, name) in palettes"
                  :key="name"
                  flat
                  no-caps
                  :style="{ background: colors.bg, color: colors.fg }"
                  :label="$t('bookReader.' + name)"
                  @click="changeStyle(name, margin)"
                />
              </div>
              <label
                >{{ $t('bookReader.margin') }}
                <input
                  type="range"
                  min="0"
                  max="12"
                  :value="margin"
                  @change="changeStyle(theme, Number($event.target.value))"
              /></label>
            </template>
          </template>
        </div>
      </template>
    </header>
    <div v-if="failed" role="alert" class="q-pa-md">{{ $t('bookReader.error') }}</div>
    <div v-else-if="format === 'epub'" ref="epubContainer" class="epub-container" />

    <div v-else-if="fixed" class="page-scroll" v-on="gestures">
      <canvas
        ref="canvas"
        :style="{ width: fontSize + '%', maxHeight: fontSize <= 100 ? '100%' : 'none' }"
      />
    </div>

    <!-- Unsupported format -->
    <div v-else class="flex flex-center column q-pa-xl">
      <q-icon name="mdi-book-alert" size="80px" color="grey-6" />
      <div class="text-h6 text-grey-4 q-mt-md">{{ $t('bookReader.unsupported') }}</div>
      <div class="text-body2 text-grey-6 q-mt-sm">{{ fileName }}</div>
      <q-btn
        class="q-mt-lg"
        color="primary"
        :href="fileUrl"
        target="_blank"
        rel="noopener noreferrer"
        icon="mdi-download"
        :label="$t('common.download')"
      />
    </div>

    <!-- Reserve space for navigation when the reader paginates the book. -->
    <div v-if="readable && !failed" class="epub-nav">
      <q-btn
        flat
        round
        icon="mdi-chevron-left"
        color="white"
        size="lg"
        :aria-label="$t('bookReader.previous')"
        @click="prevPage"
      />
      <div class="progress-info">
        <span class="text-grey-4 text-caption">{{ currentLocation }}</span>
        <q-linear-progress
          v-if="progressPct > 0"
          :value="progressPct / 100"
          color="primary"
          track-color="grey-8"
          size="3px"
          class="progress-bar"
        />
      </div>
      <q-btn
        flat
        round
        icon="mdi-chevron-right"
        color="white"
        size="lg"
        :aria-label="$t('bookReader.next')"
        @click="nextPage"
      />
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { getPositionHistory, saveViewingHistory } from 'src/features/playback/progress/historyApi'
import { bookGestures } from 'src/features/books/bookGestures'
import { registerEpubStyles } from 'src/features/books/epubStyles'
import { openPages } from 'src/features/books/bookPages'
import { logger } from 'src/shared/utils/logger'

const emit = defineEmits(['back', 'reading'])
const props = defineProps({
  fileUrl: { type: String, required: true },
  format: { type: String, required: true },
  fileName: { type: String, default: '' },
  mediaGuid: { type: String, default: null },
})

const epubContainer = ref(null)
const currentLocation = ref('')
const progressPct = ref(0)
let rendition = null
let book = null
const bookTitle = ref('')
const chapters = ref([])
const fontSize = ref(100)
const failed = ref(false)
let disposed = false
let indexed = false

const fixed = ['pdf', 'cbz', 'cbr'].includes(props.format)
const readable = fixed || props.format === 'epub'
const canvas = ref(null)
const position = ref('')
const marks = ref([])
const panel = ref('')
const palettes = {
  dark: { bg: '#1a1a1a', fg: '#eee' },
  light: { bg: '#fff', fg: '#202124' },
  sepia: { bg: '#f3e7cf', fg: '#493721' },
}
const theme = ref('dark')
const margin = ref(3)
const maxSize = fixed ? 300 : 175
const controller = new AbortController()
let pages,
  page = 0,
  busy = false
const gestures = bookGestures((delta) => {
  if (!fixed || fontSize.value <= 100) turn(delta)
})

function resize(delta) {
  fontSize.value = Math.max(75, Math.min(maxSize, fontSize.value + delta))
  rendition?.themes.fontSize(fontSize.value + '%')
}

function changeStyle(name, amount) {
  theme.value = name
  margin.value = amount
  const colors = palettes[name]
  rendition.themes.override('background-color', colors.bg, true)
  rendition.themes.override('color', colors.fg, true)
  rendition.themes.override('padding-left', amount + '%', true)
  rendition.themes.override('padding-right', amount + '%', true)
  rendition.resize()
}
function addMark() {
  marks.value = [
    { position: position.value, label: currentLocation.value || '0%' },
    ...marks.value,
  ].slice(0, 100)
  saveProgress(progressPct.value, position.value, true)
}
function removeMark(index) {
  marks.value.splice(index, 1)
  saveProgress(progressPct.value, position.value, true)
}
function goMark(mark) {
  panel.value = ''
  if (fixed) showPage(Number(mark.position.split(':')[1]) - 1)
  else if (mark.position.startsWith('epubcfi(')) rendition.display(mark.position)
}
async function showPage(index) {
  if (!pages || busy || !Number.isInteger(index) || index < 0 || index >= pages.count) return
  busy = true
  try {
    await pages.render(index, canvas.value)
    if (disposed) return
    page = index
    canvas.value.parentElement.scrollTo(0, 0)
    currentLocation.value = index + 1 + ' / ' + pages.count
    progressPct.value = (100 * (index + 1)) / pages.count
    position.value = props.format + ':' + (index + 1)
    saveProgress(progressPct.value, position.value)
  } catch {
    if (!disposed) failed.value = true
  } finally {
    busy = false
  }
}
async function initFixed() {
  try {
    const [source, saved] = await Promise.all([
      openPages(props.format, props.fileUrl, controller.signal),
      loadSavedProgress(),
    ])
    if (disposed) return
    pages = source
    const savedPage = saved?.reading_cfi?.startsWith(props.format + ':')
      ? Number(saved.reading_cfi.split(':')[1])
      : 1
    lastPosition = saved?.reading_cfi
    await showPage(
      savedPage >= 1 && savedPage <= pages.count && Number.isInteger(savedPage) ? savedPage - 1 : 0,
    )
    if (!disposed && !failed.value) {
      emit('reading')
      document.addEventListener('keyup', handleKey)
    }
  } catch {
    if (!disposed) failed.value = true
  }
}

function jump(select) {
  const chapter = chapters.value[select.value]
  select.value = ''
  if (chapter) rendition.display(chapter.href)
}

function collectChapters(entries) {
  for (const entry of entries || []) {
    if (entry.href && !/^(?:[a-z]+:|\/\/)/i.test(entry.href)) {
      chapters.value.push({ href: entry.href, label: entry.label.trim() })
    }
    collectChapters(entry.subitems)
  }
}

async function loadSavedProgress() {
  if (!props.mediaGuid) return null
  try {
    const position = await getPositionHistory(props.mediaGuid, 'book')
    if (position) {
      marks.value = (position.reading_marks || []).filter((mark) =>
        mark.position?.startsWith(fixed ? props.format + ':' : 'epubcfi('),
      )
      return position
    }
  } catch (e) {
    // No saved progress, or progress endpoint unavailable; start fresh
    logger.debug('No saved reading progress', e)
  }
  return null
}

let saveProgressTimer = null
let lastPosition = null
let lastPercentage = null

async function saveProgressNow(percentage, cfi) {
  if (!props.mediaGuid || !cfi) return
  try {
    await saveViewingHistory({
      content_type: 'book',
      content_guid: props.mediaGuid,
      progress_seconds: 0,
      duration_seconds: 0,
      progress_percentage: Math.round(percentage * 100) / 100,
      extra_data: cfi
        ? JSON.stringify(marks.value.length ? { cfi, marks: marks.value } : { cfi })
        : null,
    })
  } catch (err) {
    logger.warn('Failed to save reading progress:', err.message)
  }
}

function saveProgress(percentage, cfi, marksChanged = false) {
  // A slow EPUB index can supply the percentage after the CFI was already saved.
  if (
    !marksChanged &&
    cfi === lastPosition &&
    (lastPercentage == null || percentage === lastPercentage)
  )
    return
  lastPosition = cfi
  lastPercentage = percentage
  if (saveProgressTimer) clearTimeout(saveProgressTimer)
  saveProgressTimer = setTimeout(() => {
    saveProgressTimer = null
    saveProgressNow(percentage, cfi)
  }, 750)
}

function readingAnchor(start, end) {
  // Reflow changes page boundaries. Keep the exact passage while it's still on screen.
  if (!end || !lastPosition?.startsWith('epubcfi(') || start === lastPosition) return start
  try {
    const cfi = rendition.epubcfi
    if (cfi.compare(start, lastPosition) <= 0 && cfi.compare(lastPosition, end) < 0) {
      return lastPosition
    }
  } catch {
    // A replacement edition can invalidate a saved location.
  }
  return start
}

async function initEpub() {
  if (props.format !== 'epub' || !epubContainer.value) return

  try {
    const ePub = (await import('epubjs')).default
    if (disposed) return
    // The tokenized file endpoint has no .epub extension for epub.js to detect.
    book = ePub(props.fileUrl, { openAs: 'epub' })
    book.on?.('openFailed', () => {
      failed.value = true
    })
    rendition = book.renderTo(epubContainer.value, {
      width: '100%',
      height: '100%',
      spread: 'auto',
      flow: 'paginated',
    })

    rendition.themes.default({
      body: {
        color: '#eee',
        background: '#1a1a1a',
        'font-family': 'Georgia, serif !important',
        'line-height': '1.6 !important',
      },
      'p, div, span, h1, h2, h3, h4, h5, h6, li, td, th, a': {
        color: 'inherit !important',
      },
      a: { color: '#64b5f6 !important' },
    })

    rendition.on('relocated', ({ start, end }) => {
      if (disposed || !start?.cfi) return
      position.value = readingAnchor(start.cfi, end?.cfi)
      if (indexed) updateProgress()
      else saveProgress(progressPct.value, position.value)
    })

    const [, saved] = await Promise.all([book.ready, loadSavedProgress()])
    if (disposed) return
    registerEpubStyles(book, rendition)
    bookTitle.value = book.packaging?.metadata?.title
    collectChapters(book.navigation?.toc)
    let cfi = saved?.reading_cfi
    if (!cfi && saved?.extra_data) {
      try {
        cfi = JSON.parse(saved.extra_data)?.cfi
      } catch {
        // Older history entries can lack a usable position.
      }
    }
    lastPosition = cfi
    progressPct.value = saved?.progress_percentage || 0
    if (cfi?.startsWith('epubcfi(')) {
      try {
        await rendition.display(cfi)
      } catch {
        if (!disposed) await rendition.display()
      }
    } else {
      await rendition.display()
    }
    if (disposed) return
    emit('reading')
    // Keyboard navigation
    for (const [event, handler] of Object.entries(gestures)) rendition.on(event, handler)
    rendition.on('keyup', handleKey)
    document.addEventListener('keyup', handleKey)
    try {
      await book.locations.generate(1024)
      if (disposed) return
      indexed = true
      updateProgress()
    } catch {
      logger.debug('Book pagination unavailable')
    }
  } catch (err) {
    if (!disposed) failed.value = true
    logger.debug('Book reader initialization failed', err.name)
  }
}

function updateProgress() {
  if (!position.value) return
  const fraction = book.locations.percentageFromCfi(position.value)
  if (Number.isFinite(fraction) && fraction >= 0) {
    progressPct.value = Math.round(fraction * 10000) / 100
    currentLocation.value = Math.round(progressPct.value) + '%'
  }
  saveProgress(progressPct.value, position.value)
}

function handleKey(e) {
  if (e.target?.closest?.('select, input, button')) return
  if (e.key === 'ArrowLeft') prevPage()
  else if (e.key === 'ArrowRight') nextPage()
}

function turn(delta) {
  if (panel.value) {
    panel.value = ''
    return
  }
  if (fixed) return showPage(page + delta)
  if (delta < 0) rendition?.prev()
  else rendition?.next()
}

function prevPage() {
  turn(-1)
}

function nextPage() {
  turn(1)
}

onMounted(fixed ? initFixed : initEpub)

onBeforeUnmount(() => {
  disposed = true
  controller.abort()
  clearTimeout(saveProgressTimer)
  if (saveProgressTimer) saveProgressNow(progressPct.value, position.value)
  document.removeEventListener('keyup', handleKey)
  book?.destroy()
})
</script>

<style scoped>
.book-reader {
  /* The enclosing QPage already accounts for the app header and mobile footer. */
  position: absolute;
  inset: 0;
  display: grid;
  grid-template: auto minmax(0, 1fr) auto / minmax(0, 1fr);
  background: var(--reader-bg);
}

.book-toolbar {
  background: #171717;
  height: 52px;
  padding: 0 8px;
  display: flex;
  gap: 6px;
  align-items: center;
  color: white;
}
.book-toolbar span {
  flex: 1;
  min-width: 0;
}
.book-toolbar select {
  max-width: 35vw;
  color: white;
  background: #282828;
  padding: 8px;
  border-radius: 6px;
  border: 1px solid #444;
}

.epub-container {
  width: 100%;
  height: 100%;
  min-height: 0;
  padding: 0 3vw;
}

.reader-panel {
  position: absolute;
  top: 52px;
  right: 4px;
  max-height: 60dvh;
  overflow: auto;
  z-index: 20;
  padding: 12px;
  background: #242424;
  color: white;
  border-radius: 12px;
  box-shadow: 0 6px 22px #0006;
}
.reader-panel label {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 12px;
}
.page-scroll {
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
}
.page-scroll canvas {
  display: block;
  margin: auto;
  object-fit: contain;
}

.epub-nav {
  height: 60px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 24px;
  background: #171717;
}

.progress-info {
  display: flex;
  flex-direction: column;
  align-items: center;
  min-width: 80px;
}

.progress-bar {
  width: 120px;
  margin-top: 4px;
}
</style>
