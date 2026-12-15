<template>
  <q-page padding class="inbox">
    <h1 class="text-h5">{{ $t('mediaReview') }}</h1>
    <q-tabs
      v-model="tab"
      align="left"
      inline-label
      no-caps
      active-color="primary"
      outside-arrows
      mobile-arrows
    >
      <q-tab name="cases" icon="mdi-inbox-outline" :label="tr('Posteingang', 'Inbox')" />
      <q-tab name="calendar" icon="mdi-calendar" :label="tr('Kalender', 'Calendar')" />
      <template v-if="auth.isSuperuser">
        <q-tab name="missing" icon="mdi-magnify" :label="tr('Fehlend', 'Missing')" />
        <q-tab name="upgrades" icon="mdi-arrow-up-bold" label="Upgrades" />
        <q-tab name="trash" icon="mdi-delete-restore" :label="tr('Papierkorb', 'Trash')" />
        <q-tab name="policy" icon="mdi-cog" :label="tr('Regeln', 'Rules')" />
      </template>
    </q-tabs>
    <q-separator />
    <div class="row items-center q-my-md">
      <q-input
        v-if="tab === 'calendar'"
        v-model="start"
        type="date"
        dense
        :label="tr('31 Tage ab', '31 days from')"
      />
      <q-space />
      <template v-if="!['policy', 'trash'].includes(tab)">
        <q-btn round flat icon="mdi-chevron-left" :disable="offset === 0" @click="offset -= 100" />
        {{ offset / 100 + 1 }}
        <q-btn round flat icon="mdi-chevron-right" :disable="!more" @click="offset += 100" />
      </template>
      <q-btn round flat icon="mdi-refresh" :loading="busy" @click="load" />
    </div>
    <q-linear-progress v-if="busy" indeterminate />
    <q-form
      v-if="tab === 'policy' && cfg"
      class="q-gutter-md"
      @submit.prevent="call('policy', cfg, 'put')"
    >
      <div class="text-subtitle1">
        {{
          tr('Wünsche bei deaktiviertem Sofortdownload', 'Requests when instant downloads are off')
        }}
      </div>
      <div class="row q-gutter-md">
        <q-input
          v-model.number="cfg.days"
          type="number"
          min="1"
          max="365"
          :label="tr('Zeitraum in Tagen', 'Rolling days')"
        />
        <q-input
          v-model.number="cfg.movie_limit"
          type="number"
          min="0"
          :label="tr('Filme', 'Movies')"
        />
        <q-input
          v-model.number="cfg.show_limit"
          type="number"
          min="0"
          :label="tr('Folgen', 'Episodes')"
        />
      </div>
      <div class="text-caption">
        {{
          tr(
            '0 bedeutet unbegrenzt. Persönliche Limits haben Vorrang, sonst gilt das höchste Gruppenlimit.',
            'Zero means unlimited. Personal limits take precedence over the highest group limit.',
          )
        }}
      </div>
      <div v-for="(q, i) in cfg.quotas" :key="i" class="row items-center q-gutter-sm">
        <q-select
          class="col"
          v-model="q.subject"
          :options="[...groups, ...users]"
          option-value="guid"
          option-label="name"
          emit-value
          map-options
          :label="tr('Gruppe oder Benutzer', 'Group or user')"
        />
        <q-input
          v-model.number="q.movies"
          class="col-2"
          min="0"
          type="number"
          :label="tr('Filme', 'Movies')"
        />
        <q-input
          v-model.number="q.episodes"
          class="col-2"
          min="0"
          type="number"
          :label="tr('Folgen', 'Episodes')"
        />
        <q-btn flat round icon="mdi-delete" @click="cfg.quotas.splice(i, 1)" />
      </div>
      <q-btn
        flat
        icon="mdi-plus"
        :label="tr('Kontingent', 'Quota')"
        @click="cfg.quotas.push({ subject: null, movies: 0, episodes: 0 })"
      />
      <q-select
        v-for="key in ['approve_groups', 'uhd_groups']"
        :key="key"
        v-model="cfg[key]"
        :options="groups"
        option-value="guid"
        option-label="name"
        multiple
        use-chips
        emit-value
        map-options
        :label="
          tr('Automatische Freigabe für Gruppen', 'Automatic approval for groups') +
          ' · ' +
          (key === 'approve_groups' ? 'Auto / HD' : '4K')
        "
      />
      <q-separator />
      <q-select
        v-model="cfg.import_mode"
        :label="tr('Dateiablage', 'Import mode')"
        :options="['register', 'library', 'hardlink']"
        :hint="
          tr(
            'Hardlink behält das Original und kopiert bei getrennten Dateisystemen.',
            'Hardlink keeps the source and copies across file systems.',
          )
        "
      />
      <div class="text-subtitle1">
        {{ tr('Tags und Qualitätsprofile', 'Tags and quality profiles') }}
      </div>
      <div v-for="(r, i) in cfg.assignments" :key="i" class="row items-center q-gutter-sm">
        <q-select v-model="r.category" :options="['*', 'MOVIES', 'SHOWS']" />
        <q-input
          class="col"
          v-model="r.contains"
          :label="tr('Metadaten enthalten', 'Metadata contains')"
        />
        <q-input class="col" v-model="r.tag" label="Tag" />
        <q-select v-model="r.profile" :options="['inherit', 'standard', 'favorites']" />
        <q-btn round flat icon="mdi-delete" @click="cfg.assignments.splice(i, 1)" />
      </div>
      <q-btn
        flat
        icon="mdi-plus"
        :label="tr('Regel', 'Rule')"
        @click="cfg.assignments.push({ contains: '', category: '*', tag: '', profile: 'inherit' })"
      />
      <q-btn color="primary" type="submit" :loading="busy" :label="$t('common.save')" />
    </q-form>
    <q-list v-else-if="rows.length" separator>
      <template v-if="tab === 'cases'">
        <q-expansion-item
          v-for="r in rows"
          :key="r.case.guid"
          :label="r.title"
          :caption="
            [
              r.user,
              label(r.case.kind),
              r.case.kind === 'request' ? r.case.quality : '',
              label(r.case.status),
            ]
              .filter(Boolean)
              .join(' · ')
          "
        >
          <div class="q-pa-md">
            <q-btn
              flat
              icon="mdi-open-in-new"
              :to="'/media/' + r.case.media_item_guid"
              :label="r.title"
            />
            <p v-for="(note, i) in r.case.thread" :key="i">
              {{ new Date(note.at).toLocaleString() }} · {{ label(note.status) }} {{ note.text }}
            </p>
            <template v-if="['pending', 'waiting'].includes(r.case.status)">
              <q-input
                outlined
                v-model="comments[r.case.guid]"
                maxlength="1500"
                :label="tr('Kommentar', 'Comment')"
              />
              <div class="row q-gutter-sm q-mt-sm">
                <q-btn
                  v-for="action in actions(r.case)"
                  :key="action"
                  :color="action === 'approve' ? 'primary' : undefined"
                  :loading="busy"
                  :label="labels[action]"
                  @click="update(r.case, action)"
                />
              </div>
            </template>
          </div>
        </q-expansion-item>
      </template>
      <template v-else>
        <q-item
          v-for="r in rows"
          :key="r.guid"
          :to="tab === 'trash' ? undefined : '/media/' + r.guid"
        >
          <q-item-section>
            <q-item-label>{{ r.title }}</q-item-label>
            <q-item-label caption
              >{{ r.at ? new Date(r.at).toLocaleDateString() : '' }} {{ r.candidate }}</q-item-label
            >
          </q-item-section>
          <q-item-section side v-if="tab === 'trash'"
            ><q-btn
              icon="mdi-restore"
              flat
              :label="tr('Wiederherstellen', 'Restore')"
              :disable="busy"
              @click="restore(r.guid)"
          /></q-item-section>
        </q-item>
      </template>
    </q-list>
    <p v-else-if="!busy && tab !== 'policy'" class="text-grey text-center q-pa-lg">
      {{ tr('Keine Einträge auf dieser Seite', 'No entries on this page') }}
    </p>
  </q-page>
</template>
<script setup>
import { ref, watch } from 'vue'
import { useAuthStore } from 'stores/auth'
import { useAcquisition } from 'src/composables/useAcquisition'
const auth = useAuthStore()
const { tr, busy, call } = useAcquisition()
const tab = ref('cases'),
  start = ref(new Date().toISOString().slice(0, 10)),
  offset = ref(0),
  rows = ref([]),
  more = ref(false)
const comments = ref({}),
  cfg = ref(null),
  groups = ref([]),
  users = ref([])
const words = {
  request: ['Medienwunsch', 'Request'],
  approved: ['Freigegeben', 'Approved'],
  pending: ['Offen', 'Pending'],
  queued: ['In Warteschlange', 'Queued'],
  waiting: ['Wartet auf Freigabe zur Wiederholung', 'Waiting for retry'],
  available: ['Verfügbar', 'Available'],
  declined: ['Abgelehnt', 'Declined'],
  cancelled: ['Zurückgezogen', 'Withdrawn'],
  resolved: ['Erledigt', 'Resolved'],
  wrong_content: ['Falscher Inhalt', 'Wrong content'],
  wrong_language: ['Falsche Sprache', 'Wrong language'],
  bad_quality: ['Bildqualität', 'Video quality'],
  bad_audio: ['Ton', 'Audio'],
  broken_file: ['Defekte Datei', 'Broken file'],
  subtitles: ['Untertitel', 'Subtitles'],
  other: ['Sonstiges', 'Other'],
}
function label(value) {
  return words[value] ? tr(...words[value]) : value
}
const labels = {
  approve: tr('Freigeben', 'Approve'),
  decline: tr('Ablehnen', 'Decline'),
  comment: tr('Antworten', 'Reply'),
  resolve: tr('Erledigt', 'Resolve'),
  cancel: tr('Zurückziehen', 'Withdraw'),
}
function actions(c) {
  if (!auth.isSuperuser) return ['comment', 'cancel']
  return c.kind === 'request' ? ['approve', 'decline', 'comment'] : ['resolve', 'comment']
}
let generation = 0
async function load() {
  const id = ++generation
  rows.value = []
  more.value = false
  const path = ['calendar', 'missing', 'upgrades'].includes(tab.value)
    ? 'overview/' + tab.value
    : tab.value
  const data = await call(
    path +
      '?offset=' +
      offset.value +
      (tab.value === 'calendar' && start.value ? '&start=' + start.value : ''),
  )
  if (!data || generation !== id) return
  if (tab.value === 'policy') {
    cfg.value = data.policy
    groups.value = data.groups
    users.value = data.users
  } else {
    rows.value = data.rows || data
    more.value = data.more ?? data.length === 100
  }
}
async function update(c, action) {
  if (await call('cases/' + c.guid, { action, text: comments.value[c.guid] || '' })) {
    delete comments.value[c.guid]
    await load()
  }
}
async function restore(guid) {
  if (await call('trash/' + guid, {})) await load()
}
watch(
  [tab, start],
  () => {
    offset.value = 0
  },
  { flush: 'sync' },
)
watch([tab, start, offset], load, { immediate: true })
</script>
<style scoped>
.inbox {
  max-width: 1050px;
  margin: auto;
  overflow-wrap: anywhere;
}
</style>
