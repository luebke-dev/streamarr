<template>
  <template v-if="requestable || admin || reportable">
    <q-btn
      v-if="requestable && !sent"
      color="primary"
      rounded
      icon="mdi-inbox-arrow-down"
      :label="t('acquisition.requestMedia')"
      @click="view = 'request'"
    />
    <q-btn
      v-if="requestable && sent"
      to="/acquisition"
      flat
      icon="mdi-check"
      :label="t('acquisition.viewRequest')"
    />
    <q-btn
      v-if="reportable"
      outline
      color="grey-7"
      icon="mdi-flag-outline"
      :aria-label="$t('player.reportProblem')"
      @click="report = true"
    >
      <q-tooltip>{{ $t('player.reportProblem') }}</q-tooltip>
    </q-btn>
    <q-btn
      v-if="admin"
      outline
      color="grey-7"
      icon="mdi-tune"
      :aria-label="t('acquisition.acquisition')"
      :loading="busy && !view"
      @click="inspect"
    >
      <q-tooltip>{{ t('acquisition.acquisition') }}</q-tooltip>
    </q-btn>
    <ReportProblemDialog v-model="report" :media-uuid="target" />
    <q-dialog :model-value="!!view" @hide="view = ''">
      <q-card style="width: 640px; max-width: 96vw">
        <q-card-section class="row items-center">
          <div class="text-h6 col">{{ item.title }}</div>
          <q-btn v-close-popup round flat icon="mdi-close" />
        </q-card-section>
        <q-card-section v-if="view === 'request'" class="q-gutter-md">
          <q-select
            v-if="video"
            v-model="quality"
            :options="['auto', 'hd', '4k']"
            :label="t('acquisition.quality')"
          />
          <q-input v-model="text" maxlength="1500" autogrow :label="t('acquisition.comment')" />
          <q-btn
            color="primary"
            :loading="busy"
            :label="t('acquisition.sendRequest')"
            @click="send"
          />
          <q-btn flat to="/acquisition" :label="$t('mediaReview')" />
        </q-card-section>
        <q-card-section v-else-if="data">
          <q-chip v-for="tag in data.tags" :key="tag">{{ tag }}</q-chip>
          <q-expansion-item v-if="root" icon="mdi-radar" :label="t('acquisition.monitoring')">
            <q-select
              v-model="monitor.mode"
              emit-value
              map-options
              :options="modes"
              :label="t('acquisition.automaticAcquisition')"
            />
            <template v-if="item.media_type === 'SHOWS'">
              <q-toggle v-model="monitor.specials" label="Specials" />
              <q-select
                v-model="monitor.series_type"
                :options="['standard', 'daily', 'anime']"
                :label="t('acquisition.seriesType')"
              />
              <q-input
                v-if="monitor.series_type === 'anime'"
                v-model.number="monitor.offset"
                type="number"
                label="Anime offset"
              />
              <q-input
                v-model="mapping"
                autogrow
                :label="t('acquisition.sceneMapping')"
                hint='{"1x3":[1,2]}'
              />
            </template>
            <q-btn
              class="q-my-md"
              color="primary"
              :loading="busy"
              :label="$t('common.save')"
              @click="save"
            />
          </q-expansion-item>
          <q-expansion-item
            v-if="leaf"
            icon="mdi-file-import-outline"
            :label="t('acquisition.assignFile')"
          >
            <q-input v-model.trim="path" :label="t('acquisition.serverFilePath')" />
            <q-btn
              class="q-my-md"
              :disable="!path"
              :loading="busy"
              color="primary"
              :label="t('acquisition.registerInPlace')"
              @click="attach"
            />
          </q-expansion-item>
          <q-expansion-item default-opened icon="mdi-sort" :label="t('acquisition.releaseRanking')">
            <q-item v-for="(r, id) in data.decisions" :key="id">
              <q-item-section style="overflow-wrap: anywhere">
                <q-item-label>{{ r.title }}</q-item-label>
                <q-item-label caption>{{
                  [
                    r.quality,
                    reason(r.reason),
                    r.detail,
                    r.position != null ? t('acquisition.rank') + r.position : null,
                    r.base != null ? t('acquisition.base') + r.base : null,
                    r.score != null ? t('acquisition.total') + r.score : null,
                  ]
                    .filter((x) => x != null)
                    .join(' · ')
                }}</q-item-label>
                <q-item-label caption v-for="m in r.matches" :key="m.name"
                  >{{ m.name }} ({{ m.points }})</q-item-label
                >
                <q-item-label v-if="r.automatic_after" caption>{{
                  new Date(r.automatic_after).toLocaleString()
                }}</q-item-label>
              </q-item-section>
            </q-item>
            <div v-if="!Object.keys(data.decisions).length" class="text-grey q-pa-md">
              {{ t('acquisition.noReleases') }}
            </div>
          </q-expansion-item>
          <q-expansion-item icon="mdi-history" :label="t('acquisition.history')">
            <q-item v-for="(e, i) in data.history" :key="i"
              ><q-item-section style="overflow-wrap: anywhere"
                >{{ e.message
                }}<q-item-label caption>{{
                  new Date(e.at).toLocaleString()
                }}</q-item-label></q-item-section
              ></q-item
            >
          </q-expansion-item>
        </q-card-section>
      </q-card>
    </q-dialog>
  </template>
</template>
<script setup>
import { ref, computed } from 'vue'
import { useQuasar } from 'quasar'
import ReportProblemDialog from './ReportProblemDialog.vue'
import { useAcquisition } from 'src/composables/useAcquisition'
const props = defineProps({
  item: { type: Object, required: true },
  target: { type: String, required: true },
  admin: Boolean,
  requestable: Boolean,
})
const { busy, call, t } = useAcquisition()
const $q = useQuasar()
const leaf = computed(() => ['MOVIES', 'EPISODES'].includes(props.item.media_type))
const root = computed(
  () =>
    props.item.media_type === 'MOVIES' ||
    (props.item.media_type === 'SHOWS' && !props.item.parent_guid),
)
const video = computed(() => leaf.value || ['SHOWS', 'SEASONS'].includes(props.item.media_type))
const reportable = computed(() => leaf.value && !props.requestable)
function reason(value) {
  return (
    {
      selected: t('acquisition.selected'),
      blocked: t('acquisition.blocked'),
      no_link: t('acquisition.noUsableLink'),
      lower_rank: t('acquisition.lowerRank'),
      quality: t('acquisition.excludedQuality'),
      plugin_rejected: t('acquisition.rejectedByScoring'),
      format_minimum: t('acquisition.belowMinimumFormatScore'),
    }[value] || value
  )
}
const sent = ref(false)
const view = ref(''),
  data = ref(null),
  text = ref(''),
  quality = ref('auto'),
  path = ref(''),
  monitor = ref({}),
  mapping = ref('{}'),
  report = ref(false)
const modes = computed(() =>
  Object.entries({
    none: t('acquisition.off'),
    all: t('acquisition.all'),
    ...(props.item.media_type === 'SHOWS'
      ? {
          first: t('acquisition.firstSeason'),
          last: t('acquisition.latestSeason'),
          pilot: 'Pilot',
          existing: t('acquisition.existing'),
          future: t('acquisition.future'),
          missing: t('acquisition.missingAction'),
        }
      : {}),
  }).map(([value, label]) => ({ value, label })),
)
const base = 'item/' + props.item.guid
async function send() {
  if (
    await call('item/' + props.target + '/requests', { quality: quality.value, text: text.value })
  ) {
    sent.value = true
    view.value = ''
  }
}
async function inspect() {
  data.value = await call(base)
  if (!data.value) return
  monitor.value = data.value.monitor || {
    mode: 'none',
    series_type: 'standard',
    offset: 0,
    specials: false,
  }
  mapping.value = JSON.stringify(monitor.value.mapping || {})
  view.value = 'admin'
}
async function save() {
  try {
    monitor.value.mapping = JSON.parse(mapping.value)
  } catch {
    $q.notify({ type: 'negative', message: t('acquisition.invalidJson') })
    return
  }
  if (await call(base + '/monitor', monitor.value, 'put')) view.value = ''
}
async function attach() {
  if (await call(base + '/import', { path: path.value })) {
    path.value = ''
    await inspect()
  }
}
</script>
