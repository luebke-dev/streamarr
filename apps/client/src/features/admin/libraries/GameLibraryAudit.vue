<template>
  <q-card flat bordered class="admin-card audit">
    <q-card-section>
      <div class="row items-center q-col-gutter-md">
        <div class="col-12 col-sm">
          <div class="text-h6">{{ tr('title') }}</div>
          <div class="text-caption text-grey-5">{{ tr('scope') }}</div>
        </div>
        <div class="col-auto">
          <q-btn
            color="primary"
            no-caps
            icon="mdi-folder-search-outline"
            :label="tr('scan')"
            :loading="busy"
            @click="load"
          />
        </div>
      </div>
      <div v-if="data?.checked_at" class="text-caption text-grey-5 q-mt-sm">
        {{ tr('lastChecked') }} · {{ new Date(data.checked_at * 1000).toLocaleString(locale) }}
      </div>
      <q-checkbox
        v-model="verify"
        dense
        class="q-mt-md text-caption"
        :disable="busy"
        :label="tr('compare')"
      />
      <div v-if="error" role="alert" class="text-warning q-mt-sm">{{ tr(error) }}</div>
    </q-card-section>
    <q-linear-progress v-if="busy" indeterminate />
    <template v-if="data">
      <q-card-section class="q-pt-none">
        <div v-if="data.incomplete" role="alert" class="text-warning">{{ tr('partial') }}</div>
        <div v-if="data.unchecked_hashes" class="text-warning">
          {{ tr('skipped', { count: data.unchecked_hashes }) }}
        </div>
        <div class="row justify-between items-center q-mb-sm">
          <span>{{ tr('measured') }}</span>
          <strong>{{ formatFileSize(data.platforms.reduce((sum, p) => sum + p.bytes, 0)) }}</strong>
        </div>
        <div class="tiles">
          <div v-for="p in data.platforms" :key="p.key" class="tile">
            <div class="text-weight-medium">
              {{ p.key === 'unknown' ? tr('unknown') : p.label }}
            </div>
            <div class="row items-baseline justify-between">
              <strong>{{ p.count.toLocaleString(locale) }}</strong>
              <span class="text-teal-4">{{ formatFileSize(p.bytes) }}</span>
            </div>
            <div class="text-caption text-grey-5" v-if="p.core">
              {{ p.core }}
              <span v-if="p.bios != null" :class="p.bios ? 'text-teal-4' : 'text-warning'">
                · {{ tr(p.bios ? 'biosFound' : 'biosMissing') }}</span
              >
            </div>
          </div>
        </div>
        <p class="text-caption text-grey-5 q-my-sm">{{ tr('limits') }}</p>
      </q-card-section>
      <q-expansion-item v-if="data.storage.length" icon="mdi-harddisk" :label="tr('pcStorage')">
        <q-list separator>
          <q-item v-for="(row, index) in data.storage" :key="index">
            <q-item-section
              >{{ row.source }} · {{ row.folder || tr('shared') }}
              <q-item-label v-if="row.executable" caption>{{ tr('binary') }}</q-item-label>
            </q-item-section>
            <q-item-section side>{{ formatFileSize(row.bytes) }}</q-item-section>
          </q-item>
        </q-list>
      </q-expansion-item>
      <q-separator />
      <div class="row items-center justify-between q-pa-md">
        <strong>{{ tr('results') }}</strong>
        <q-btn
          flat
          no-caps
          color="primary"
          icon-right="mdi-chevron-right"
          to="/admin/libraries/games?section=runners"
          :label="t('adminRuntimes.runners')"
        />
      </div>
      <div v-if="!data.issues.length && !data.incomplete" class="q-px-md q-pb-md text-teal-4">
        {{ tr('clear') }}
      </div>
      <q-expansion-item
        v-for="issue in data.issues"
        :key="issue.key"
        :header-class="
          ['external', 'unverified'].includes(issue.key) ? 'text-grey-4' : 'text-warning'
        "
        group="audit"
      >
        <template #header>
          <q-item-section>{{ tr('issues.' + issue.key) }}</q-item-section>
          <q-item-section side>{{ issue.count.toLocaleString(locale) }}</q-item-section>
        </template>
        <div v-if="issue.count > issue.examples.length" class="q-px-md text-caption">
          {{ tr('sample', { count: issue.examples.length }) }}
        </div>
        <q-list class="examples">
          <q-item
            v-for="(game, i) in issue.examples"
            :key="i"
            clickable
            :to="'/media/' + game.guid"
          >
            <q-item-section
              >{{ game.title
              }}<q-item-label caption v-if="game.related">{{
                game.related
              }}</q-item-label></q-item-section
            >
            <q-item-section side><q-icon name="mdi-chevron-right" /></q-item-section>
          </q-item>
        </q-list>
      </q-expansion-item>
    </template>
  </q-card>
</template>

<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  inspectGameLibrary,
  getLastGameAudit,
} from 'src/features/admin/game-runtimes/gameRuntimesService'
import { formatFileSize } from 'src/shared/composables/useMediaFormatters'
const { t, locale } = useI18n()
const tr = (key, values) => t('gameAudit.' + key, values || {})
const busy = ref(false)
const verify = ref(false)
const error = ref('')
const data = ref(null)
let controller
onMounted(async () => {
  const request = new AbortController()
  controller = request
  try {
    const report = await getLastGameAudit(request.signal)
    if (!request.signal.aborted && report) data.value = report
  } catch {
    // Older servers only offer manual inspection.
  }
})
async function load() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  controller?.abort()
  controller = new AbortController()
  try {
    data.value = await inspectGameLibrary(verify.value, controller.signal)
  } catch (e) {
    error.value = e.response?.status === 409 ? 'running' : 'error'
  } finally {
    busy.value = false
  }
}
onUnmounted(() => controller?.abort())
</script>

<style scoped>
.tiles {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(158px, 100%), 1fr));
  gap: 8px;
}
.tile {
  background: #80808014;
  padding: 10px 12px;
  border-radius: 8px;
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
}
.tile strong {
  font-size: 1.3rem;
}
.examples {
  max-height: 36vh;
  overflow: auto;
}
</style>
