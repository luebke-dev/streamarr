<template>
  <div class="firmware">
    <q-btn
      flat
      dense
      no-caps
      align="left"
      icon="mdi-chip"
      :color="failed || missing ? 'warning' : 'primary'"
      :loading="loading && !systems.length"
      :label="missing ? tr('biosCount', { count: missing }) : tr('bios')"
      @click="open"
    />
    <q-dialog v-model="visible" :persistent="busy">
      <q-card class="firmware-panel" dark>
        <q-card-section class="q-pb-sm">
          <div class="row items-center no-wrap">
            <h2 class="col text-h6 q-ma-none">{{ tr('bios') }}</h2>
            <q-btn
              flat
              round
              dense
              icon="mdi-close"
              :aria-label="t('common.close')"
              :disable="busy"
              v-close-popup
            />
          </div>
          <p class="text-body2 text-grey-5 q-mt-sm">{{ tr('biosHint') }}</p>
          <q-input outlined dense clearable v-model="query" :placeholder="tr('searchBios')">
            <template #prepend><q-icon name="mdi-magnify" /></template>
          </q-input>
          <q-linear-progress
            v-if="busy || loading"
            class="q-mt-sm"
            :indeterminate="!progress"
            :value="progress"
          />
        </q-card-section>
        <q-card-section class="systems q-pt-sm">
          <q-banner v-if="failed" rounded class="bg-grey-10 text-warning">
            {{ tr('checkFailed') }}
            <template #action
              ><q-btn no-caps flat :label="t('common.retry')" @click="load"
            /></template>
          </q-banner>
          <q-list v-else separator>
            <q-expansion-item
              v-for="row in filtered"
              :key="row.platform"
              :label="row.title"
              :caption="row.core"
              :header-class="row.missing ? 'text-warning' : ''"
              :icon="row.missing ? 'mdi-alert-circle-outline' : 'mdi-chip'"
            >
              <section v-for="(group, i) in row.groups" :key="i" class="q-px-md q-pb-md">
                <div class="text-subtitle2">
                  {{ tr(group.requirement === 'required' ? 'requiredBios' : group.requirement) }}
                  <span
                    v-if="group.requirement === 'required' && group.paths.length > 1"
                    class="text-caption text-grey-5"
                  >
                    · {{ tr('oneOf') }}</span
                  >
                </div>
                <div v-for="path in slots(group)" :key="path" class="file-row">
                  <q-icon
                    v-if="group.present.includes(path)"
                    name="mdi-check-circle"
                    color="positive"
                    :aria-label="tr('present')"
                  />
                  <q-icon
                    v-else-if="group.invalid.includes(path)"
                    name="mdi-alert"
                    color="warning"
                    :aria-label="tr('invalidBios')"
                  />
                  <q-icon v-else name="mdi-file-outline" color="grey-6" />
                  <div class="col">
                    <code>{{ path }}</code>
                    <div
                      class="text-caption"
                      :class="group.invalid.includes(path) ? 'text-warning' : 'text-grey-5'"
                    >
                      {{ label(group, path) }}
                    </div>
                  </div>
                  <q-btn
                    flat
                    round
                    dense
                    icon="mdi-upload-outline"
                    :disable="busy"
                    :aria-label="tr('uploadBios', { path })"
                    @click="pick(row.platform, path)"
                  />
                </div>
              </section>
            </q-expansion-item>
            <div v-if="!loading && !filtered.length" class="q-pa-md text-grey-5">
              {{ tr('nothingFound') }}
            </div>
          </q-list>
        </q-card-section>
        <input type="file" ref="picker" hidden @change="onFile" />
      </q-card>
    </q-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { getFirmware, uploadFirmware } from './gameRuntimesService'
const { t } = useI18n()
const tr = (key, vars) => t('adminRuntimes.' + key, vars)
const $q = useQuasar()
const visible = ref(false)
const picker = ref(null)
const systems = ref([])
const loading = ref(false)
const busy = ref(false)
const failed = ref(false)
const progress = ref(0)
const query = ref('')
let selection
const missing = computed(() => systems.value.filter((s) => s.missing).length)
const filtered = computed(() => {
  const filter = (query.value || '').trim().toLowerCase()
  if (!filter) return systems.value
  return systems.value.filter((s) =>
    [s.title, s.platform, s.core, ...s.groups.flatMap(slots)]
      .join(' ')
      .toLowerCase()
      .includes(filter),
  )
})
function slots(group) {
  return [...new Set([...group.present, ...group.invalid, ...group.paths])]
}
function label(group, path) {
  if (group.present.includes(path)) return tr('present')
  if (group.invalid.includes(path)) return tr('invalidBios')
  if (path.includes('*')) return tr('addFile')
  if (group.missing) return tr('missing')
  return tr('notPresent')
}
async function load() {
  if (loading.value) return
  loading.value = true
  try {
    const data = await getFirmware()
    systems.value = [...data].sort(
      (a, b) => Number(b.missing) - Number(a.missing) || a.title.localeCompare(b.title),
    )
    failed.value = false
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}
function open() {
  query.value = ''
  visible.value = true
  load()
}
function pick(platform, pattern) {
  selection = { platform, pattern }
  picker.value.value = ''
  picker.value.click()
}
function onFile(event) {
  const file = event.target.files?.[0]
  if (!file || busy.value || !selection) return
  const { platform, pattern } = selection
  const path = pattern.includes('*')
    ? pattern.substring(0, pattern.lastIndexOf('/') + 1) + file.name
    : pattern
  if (
    !file.size ||
    file.size > 1024 ** 3 ||
    !file.name.toLowerCase().endsWith(path.slice(path.lastIndexOf('.')).toLowerCase())
  ) {
    $q.notify({ type: 'negative', message: tr('invalidBios') })
    return
  }
  send(platform, path, file)
}
async function send(platform, path, file, revision) {
  busy.value = true
  progress.value = 0
  try {
    await uploadFirmware(platform, path, file, revision, (event) => {
      progress.value = event.total ? event.loaded / event.total : 0
    })
    await load()
    $q.notify({ type: 'positive', message: tr('saved') })
  } catch (error) {
    const detail = error.response?.data?.detail
    if (error.response?.status === 409 && detail?.revision && !revision) {
      $q.dialog({
        title: tr('replace'),
        message: tr('replaceHint', { path, name: file.name }),
        ok: { label: tr('replace'), color: 'negative', flat: true },
        cancel: { label: t('common.cancel'), flat: true },
      }).onOk(() => send(platform, path, file, detail.revision))
    } else {
      $q.notify({
        type: 'negative',
        message: tr(error.response?.status === 422 ? 'invalidBios' : 'uploadFailed'),
      })
    }
  } finally {
    busy.value = false
    progress.value = 0
  }
}
onMounted(load)
</script>

<style scoped>
.firmware {
  flex: 1;
  min-width: 0;
}
.firmware-panel {
  width: 620px;
  max-width: 96vw;
  display: flex;
  flex-direction: column;
  max-height: 88dvh;
}
.systems {
  overflow-y: auto;
  overscroll-behavior: contain;
}
.file-row {
  display: flex;
  gap: 10px;
  align-items: center;
  padding: 8px 0;
}
code {
  overflow-wrap: anywhere;
  font-size: 0.83rem;
}
</style>
