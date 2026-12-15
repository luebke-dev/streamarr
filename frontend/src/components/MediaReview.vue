<template>
  <div v-if="requestable || admin || reportable" class="row q-gutter-xs items-center q-mt-sm">
    <q-btn
      v-if="requestable && !sent"
      color="primary"
      rounded
      icon="mdi-inbox-arrow-down"
      :label="tr('Medium wünschen', 'Request media')"
      @click="view = 'request'"
    />
    <q-btn
      v-if="requestable && sent"
      to="/acquisition"
      flat
      icon="mdi-check"
      :label="tr('Wunsch anzeigen', 'View request')"
    />
    <q-btn
      v-if="reportable"
      flat
      dense
      icon="mdi-flag-outline"
      :label="$t('player.reportProblem')"
      @click="report = true"
    />
    <q-btn
      v-if="admin"
      flat
      dense
      icon="mdi-tune"
      :label="tr('Beschaffung', 'Acquisition')"
      @click="inspect"
    />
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
            :label="tr('Qualität', 'Quality')"
          />
          <q-input v-model="text" maxlength="1500" autogrow :label="tr('Kommentar', 'Comment')" />
          <q-btn
            color="primary"
            :loading="busy"
            :label="tr('Anfrage senden', 'Send request')"
            @click="send"
          />
          <q-btn flat to="/acquisition" :label="$t('mediaReview')" />
        </q-card-section>
        <q-card-section v-else-if="data">
          <q-chip v-for="tag in data.tags" :key="tag">{{ tag }}</q-chip>
          <q-expansion-item v-if="root" icon="mdi-radar" :label="tr('Überwachung', 'Monitoring')">
            <q-select
              v-model="monitor.mode"
              emit-value
              map-options
              :options="modes"
              :label="tr('Automatische Beschaffung', 'Automatic acquisition')"
            />
            <template v-if="item.media_type === 'SHOWS'">
              <q-toggle v-model="monitor.specials" label="Specials" />
              <q-select
                v-model="monitor.series_type"
                :options="['standard', 'daily', 'anime']"
                :label="tr('Serientyp', 'Series type')"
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
                :label="tr('Zuordnung von Szenennummern', 'Scene mapping')"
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
            :label="tr('Datei zuordnen', 'Assign file')"
          >
            <q-input
              v-model.trim="path"
              :label="tr('Dateipfad auf dem Server', 'Server file path')"
            />
            <q-btn
              class="q-my-md"
              :disable="!path"
              :loading="busy"
              color="primary"
              :label="tr('Am Speicherort registrieren', 'Register in place')"
              @click="attach"
            />
          </q-expansion-item>
          <q-expansion-item
            default-opened
            icon="mdi-sort"
            :label="tr('Release-Auswahl', 'Release ranking')"
          >
            <q-item v-for="(r, id) in data.decisions" :key="id">
              <q-item-section style="overflow-wrap: anywhere">
                <q-item-label>{{ r.title }}</q-item-label>
                <q-item-label caption>{{
                  [
                    r.quality,
                    reason(r.reason),
                    r.detail,
                    r.position != null ? tr('Rang ', 'Rank ') + r.position : null,
                    r.base != null ? tr('Basis ', 'Base ') + r.base : null,
                    r.score != null ? tr('Gesamt ', 'Total ') + r.score : null,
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
              {{ tr('Keine Releases', 'No releases') }}
            </div>
          </q-expansion-item>
          <q-expansion-item icon="mdi-history" :label="tr('Verlauf', 'History')">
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
  </div>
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
const { busy, call, tr } = useAcquisition()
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
      selected: tr('Beste Wahl', 'Selected'),
      blocked: tr('Gesperrt', 'Blocked'),
      no_link: tr('Kein nutzbarer Link', 'No usable link'),
      lower_rank: tr('Niedriger bewertet', 'Lower rank'),
      quality: tr('Qualität ausgeschlossen', 'Excluded quality'),
      plugin_rejected: tr('Durch Bewertung ausgeschlossen', 'Rejected by scoring'),
      format_minimum: tr('Zu wenige Formatpunkte', 'Below minimum format score'),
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
    none: tr('Aus', 'Off'),
    all: tr('Alle', 'All'),
    ...(props.item.media_type === 'SHOWS'
      ? {
          first: tr('Erste Staffel', 'First season'),
          last: tr('Letzte Staffel', 'Latest season'),
          pilot: 'Pilot',
          existing: tr('Vorhandene', 'Existing'),
          future: tr('Künftige', 'Future'),
          missing: tr('Fehlende', 'Missing'),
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
    $q.notify({ type: 'negative', message: tr('Ungültiges JSON', 'Invalid JSON') })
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
