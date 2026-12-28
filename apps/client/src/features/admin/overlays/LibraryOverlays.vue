<template>
  <q-card flat bordered class="admin-card library-overlays">
    <q-card-section>
      <div class="row items-center q-col-gutter-sm">
        <div class="col text-h6">{{ t('adminOverlays.title') }}</div>
        <q-btn-toggle
          v-if="library === 'books'"
          v-model="bookScope"
          no-caps
          unelevated
          rounded
          dense
          color="grey-10"
          :options="['BOOK', 'AUDIOBOOK'].map(option)"
        />
      </div>
      <q-tabs
        v-model="surface"
        class="q-mt-sm"
        align="left"
        dense
        no-caps
        active-color="primary"
        indicator-color="primary"
      >
        <q-tab name="poster" :label="t('adminOverlays.targets.POSTER')" />
        <q-tab name="continue" :label="t('viewingHistory.continue')" />
        <q-tab v-if="policy" name="preview" :label="t('adminOverlays.badges.live_preview')" />
      </q-tabs>
      <q-separator />
      <q-skeleton v-if="loading" class="q-mt-md" height="186px" />
      <div v-else-if="error" class="text-negative q-mt-md" role="alert">
        {{ t('adminOverlays.loadFailed') }}
        <q-btn flat no-caps :label="t('common.retry')" @click="load" />
      </div>
      <LibraryPreviewSettings
        v-else-if="surface === 'preview' && policy"
        :key="policy.guid"
        :row="policy"
        :game="scope === 'GAME'"
        @saved="onSaved"
      />
      <div v-else class="configuration">
        <div class="preview">
          <div
            class="example"
            :class="[
              scope.toLowerCase(),
              {
                'continue-example': continuing,
                'live-example': continuing && policy?.enabled && policy.preview.card !== 'off',
              },
            ]"
          >
            <q-icon :name="example.icon" size="52px" />
            <strong v-if="!continuing">{{ example.title }}</strong>
            <PosterBadges :badges="preview" :inset="continuing" />
          </div>
          <PosterCaption
            v-if="continuing"
            :item="{ title: example.title, year: selected.has('year') ? 2026 : null }"
          />
          <div class="text-caption text-grey-5">{{ t('adminOverlays.example') }}</div>
        </div>
        <q-list class="switches">
          <q-item
            v-for="row in fields"
            :key="row.guid"
            tag="label"
            class="rounded-borders"
            clickable
          >
            <q-item-section avatar><q-icon :name="icons[row.badge]" size="21px" /></q-item-section>
            <q-item-section>
              <q-item-label>{{ fieldName(row) }}</q-item-label>
              <q-item-label v-if="row.badge === 'resolution'" caption>
                {{
                  t(
                    scope === 'SHOW' && !continuing
                      ? 'adminOverlays.seriesQuality'
                      : 'adminOverlays.videoQuality',
                  )
                }}
              </q-item-label>
            </q-item-section>
            <q-item-section side>
              <q-toggle
                :model-value="row.enabled"
                :disable="busy.has(row.guid)"
                :aria-label="fieldName(row)"
                @update:model-value="toggle(row, $event)"
              />
            </q-item-section>
          </q-item>
        </q-list>
      </div>
    </q-card-section>
    <template v-if="!loading && !error && surface === 'poster'">
      <q-separator />
      <q-card-section>
        <div class="row items-center q-gutter-sm">
          <div class="col text-subtitle2">{{ t('adminOverlays.custom') }}</div>
          <q-btn
            no-caps
            flat
            dense
            color="primary"
            icon="mdi-plus"
            :label="t('adminOverlays.addTemplate')"
            @click="openEditor()"
          />
        </div>
        <q-list v-if="custom.length" class="custom-list q-mt-sm">
          <q-item v-for="row in custom" :key="row.guid">
            <q-item-section>
              <q-item-label>{{ row.name }}</q-item-label>
              <q-item-label caption
                >{{ t('adminOverlays.targets.' + row.target) }} ·
                {{ option(row.media_scope).label }}</q-item-label
              >
            </q-item-section>
            <q-item-section side>
              <q-toggle
                :aria-label="row.name"
                :model-value="row.enabled"
                :disable="busy.has(row.guid)"
                @update:model-value="toggle(row, $event)"
              />
            </q-item-section>
            <q-item-section side>
              <q-btn
                icon="mdi-dots-vertical"
                round
                flat
                dense
                :aria-label="t('common.actions') + ' ' + row.name"
              >
                <q-menu auto-close dark>
                  <q-list>
                    <q-item v-if="!row.is_system" clickable @click="openEditor(row)">
                      <q-item-section avatar><q-icon name="mdi-pencil-outline" /></q-item-section>
                      <q-item-section>{{ t('common.edit') }}</q-item-section>
                    </q-item>
                    <q-item clickable :disable="!row.enabled" @click="rerender(row)">
                      <q-item-section avatar
                        ><q-icon name="mdi-image-refresh-outline"
                      /></q-item-section>
                      <q-item-section>{{ t('adminOverlays.rerender') }}</q-item-section>
                    </q-item>
                    <q-item
                      v-if="!row.is_system"
                      clickable
                      class="text-negative"
                      @click="confirmDelete(row)"
                    >
                      <q-item-section avatar><q-icon name="mdi-delete-outline" /></q-item-section>
                      <q-item-section>{{ t('common.delete') }}</q-item-section>
                    </q-item>
                  </q-list>
                </q-menu>
              </q-btn>
            </q-item-section>
          </q-item>
        </q-list>
      </q-card-section>
    </template>
    <OverlayEditorDialog
      v-if="editing"
      :template="editing"
      :scopes="scopeOptions"
      @close="editing = null"
      @saved="onSaved"
    />
  </q-card>
</template>

<script setup>
import { computed, defineAsyncComponent, onMounted, ref, watch } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import LibraryPreviewSettings from './LibraryPreviewSettings.vue'
import PosterBadges from 'src/features/library/artwork/PosterBadges.vue'
import PosterCaption from 'src/features/library/artwork/PosterCaption.vue'
import {
  deleteOverlayTemplate,
  listOverlayTemplates,
  rerenderOverlayTemplate,
  updateOverlayTemplate,
} from './overlayService'

const OverlayEditorDialog = defineAsyncComponent(() => import('./OverlayEditorDialog.vue'))
const props = defineProps({ library: { type: String, required: true } })
const { t } = useI18n()
const $q = useQuasar()
const bookScope = ref('BOOK')
const surface = ref('poster')
const continuing = computed(() => surface.value === 'continue')
const scopes = { movies: 'MOVIE', shows: 'SHOW', games: 'GAME', music: 'MUSIC' }
const scope = computed(() => scopes[props.library] || bookScope.value)
const video = computed(() => ['MOVIE', 'SHOW'].includes(scope.value))
const option = (value) => ({ value, label: t('adminOverlays.scopes.' + value) })
const scopeOptions = computed(() =>
  (video.value ? ['MOVIE', 'SHOW', 'BOTH'] : [scope.value]).map(option),
)
const icons = {
  play_time: 'mdi-timer-outline',
  parking: 'mdi-pause-circle-outline',
  year: 'mdi-calendar-outline',
  availability: 'mdi-cloud-check-outline',
  resolution: 'mdi-monitor-screenshot',
  hdr: 'mdi-hdr',
  age: 'mdi-shield-account-outline',
  progress: 'mdi-progress-clock',
  format: 'mdi-file-document-outline',
}
const examples = {
  MOVIE: { icon: 'mdi-orbit', title: 'ECLIPSE' },
  SHOW: { icon: 'mdi-weather-night', title: 'AFTER DARK' },
  MUSIC: { icon: 'mdi-record-circle-outline', title: 'B-SIDE', format: 'FLAC' },
  GAME: { icon: 'mdi-controller', title: 'APEX RUN' },
  BOOK: { icon: 'mdi-feather', title: 'SOLSTICE', format: 'EPUB' },
  AUDIOBOOK: { icon: 'mdi-waveform', title: 'SOLSTICE', format: 'M4B' },
}
const example = computed(() => examples[scope.value])
const rows = ref([])
const loading = ref(true)
const error = ref(false)
const busy = ref(new Set())
const editing = ref(null)
const policy = computed(() =>
  rows.value.find(
    (row) =>
      row.media_scope === scope.value &&
      row.continue_card &&
      row.badge === 'live_preview' &&
      row.preview,
  ),
)
watch(scope, () => {
  if (surface.value === 'preview' && !policy.value) surface.value = 'poster'
})
const fields = computed(() =>
  rows.value
    .filter(
      (r) =>
        r.badge &&
        r.badge !== 'live_preview' &&
        r.media_scope === scope.value &&
        Boolean(r.continue_card) === continuing.value,
    )
    .sort((a, b) => a.z_order - b.z_order),
)
const fieldName = (row) => t('adminOverlays.badges.' + row.badge)
const custom = computed(() =>
  rows.value.filter(
    (r) => !r.badge && (r.media_scope === scope.value || (video.value && r.media_scope === 'BOTH')),
  ),
)
const selected = computed(() => new Set(fields.value.filter((r) => r.enabled).map((r) => r.badge)))
const preview = computed(() => {
  const active = selected.value
  const remote = ['MOVIE', 'SHOW', 'MUSIC'].includes(scope.value)
  return {
    show_parking: active.has('parking'),
    show_play_time: active.has('play_time'),
    game:
      scope.value === 'GAME'
        ? { parked: true, parked_seconds: 480, park_remaining_seconds: 720, play_seconds: 2685 }
        : null,
    local: active.has('availability') && !remote,
    downloadable: active.has('availability') && remote,
    resolution: active.has('resolution') ? '1080p' : null,
    resolution_counts:
      active.has('resolution') && !continuing.value && scope.value === 'SHOW'
        ? { '1080p': 9, '4K': 1 }
        : null,
    hdr: active.has('hdr'),
    min_age: active.has('age') ? 12 : null,
    progress: active.has('progress') ? 42 : null,
    format: active.has('format') ? example.value.format : null,
  }
})

async function load() {
  error.value = false
  loading.value = true
  try {
    rows.value = await listOverlayTemplates()
  } catch {
    error.value = true
  } finally {
    loading.value = false
  }
}
function openEditor(row) {
  editing.value = row || { media_scope: scope.value }
}
function onSaved(saved) {
  const i = rows.value.findIndex((r) => r.guid === saved.guid)
  if (i < 0) rows.value.push(saved)
  else rows.value[i] = saved
  editing.value = null
}
function failed() {
  $q.notify({ type: 'negative', message: t('adminOverlays.saveFailed') })
}
async function toggle(row, value) {
  if (busy.value.has(row.guid)) return
  const previous = row.enabled
  busy.value.add(row.guid)
  row.enabled = value
  try {
    await updateOverlayTemplate(row.guid, { enabled: value })
  } catch {
    row.enabled = previous
    failed()
  } finally {
    busy.value.delete(row.guid)
  }
}
async function rerender(row) {
  try {
    await rerenderOverlayTemplate(row.guid)
    $q.notify({ type: 'positive', message: t('adminOverlays.rerenderQueued') })
  } catch {
    failed()
  }
}
function confirmDelete(row) {
  $q.dialog({
    title: t('adminOverlays.deleteConfirmTitle'),
    message: t('adminOverlays.deleteConfirm', { name: row.name }),
    ok: { label: t('common.delete'), color: 'negative' },
    cancel: true,
    dark: true,
  }).onOk(async () => {
    try {
      await deleteOverlayTemplate(row.guid)
      rows.value = rows.value.filter((r) => r.guid !== row.guid)
    } catch {
      failed()
    }
  })
}
onMounted(load)
</script>

<style scoped>
.library-overlays {
  container-type: inline-size;
}
.configuration {
  display: grid;
  grid-template-columns: minmax(160px, 30%) minmax(0, 1fr);
  align-items: center;
  gap: 24px;
  max-width: 860px;
  margin: 16px auto 0;
}
.preview {
  display: grid;
  justify-items: center;
  gap: 8px;
  align-self: center;
}
.example {
  --accent: #e08556;
  position: relative;
  isolation: isolate;
  display: flex;
  flex-direction: column;
  place-items: center;
  justify-content: center;
  gap: 12px;
  width: 156px;
  aspect-ratio: 2/3;
  overflow: hidden;
  border-radius: 12px;
  color: #fff;
  font-size: 14px;
  letter-spacing: 2px;
  background:
    radial-gradient(circle at 75% 15%, var(--accent), transparent 44%),
    linear-gradient(155deg, #303648 10%, #111624 72%);
}
.example::after {
  content: '';
  position: absolute;
  inset: 0;
  z-index: -1;
  background: repeating-radial-gradient(circle at 24% 14%, transparent 0 16px, #ffffff1c 17px 18px);
  mask-image: linear-gradient(170deg, black, transparent 90%);
}
.example :deep(.file-badges),
.example :deep(.parked-game),
.example :deep(.age-badge) {
  letter-spacing: normal;
}
.example.show {
  --accent: #5256c8;
}
.example.book {
  --accent: #0ca485;
}
.example.game {
  --accent: #c24874;
}
.example.audiobook {
  --accent: #9c64b8;
}
.example.music,
.example.audiobook {
  aspect-ratio: 1/1;
  gap: 4px;
}
.example.music {
  --accent: #297fac;
}
.example.continue-example {
  width: min(100%, 225px);
  aspect-ratio: 16 / 9;
}
.example.continue-example.music {
  width: 140px;
  aspect-ratio: 1;
}
.example.live-example {
  background:
    linear-gradient(165deg, transparent 48%, #111624 90%),
    radial-gradient(ellipse at 70% 20%, var(--accent), transparent 68%), #323b50;
}
.example.live-example::after {
  inset: 0;
  background: none;
  border: 2px solid #38a7ff;
  mask-image: none;
  border-radius: inherit;
}
.preview .poster-caption {
  text-align: center;
  margin-bottom: 4px;
  padding-top: 0;
}
.switches :deep(.q-item) {
  min-height: 44px;
  padding: 4px 8px;
}
.switches :deep(.q-item__section--avatar) {
  min-width: 36px;
  color: #bcc3cf;
}
.custom-list :deep(.q-item) {
  padding-inline: 0;
  overflow-wrap: anywhere;
}
@container (max-width: 520px) {
  .configuration {
    grid-template-columns: 1fr;
    gap: 10px;
  }
  .example {
    width: 130px;
    font-size: 12px;
  }
  .example.music,
  .example.audiobook {
    width: 158px;
  }
  .switches :deep(.q-item) {
    padding-inline: 0;
  }
}
@container (max-width: 420px) {
  .switches :deep(.q-item__section--side:last-child) {
    padding-left: 6px;
  }
  .switches :deep(.q-item__section--avatar) {
    min-width: 30px;
    padding-right: 8px;
  }
}
</style>
