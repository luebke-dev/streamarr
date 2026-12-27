<template>
  <q-dialog :model-value="true" :persistent="!!pending" @hide="$emit('close')">
    <q-card class="save-dialog column no-wrap" @click.stop>
      <q-card-section class="row items-center no-wrap q-pb-sm">
        <q-btn
          v-if="preview"
          flat
          round
          dense
          class="q-mr-sm"
          icon="mdi-arrow-left"
          :aria-label="t('common.back')"
          :disable="!!pending"
          @click="back"
        />
        <div class="col">
          <div class="text-h6">{{ t(preview ? 'gameSaves.preview' : 'gameSaves.title') }}</div>
          <div class="text-caption text-grey-5 ellipsis">{{ title }}</div>
        </div>
        <q-btn
          v-close-popup
          flat
          dense
          round
          icon="mdi-close"
          :aria-label="t('common.close')"
          :disable="!!pending"
        />
      </q-card-section>
      <q-linear-progress v-if="pending" indeterminate />
      <q-card-section class="scroll q-pt-sm">
        <div v-if="error" role="alert" class="notice text-warning">
          {{ errorText(error) }}
        </div>
        <div v-else-if="notice" role="status" class="notice text-positive">
          {{ t('gameSaves.' + notice) }}
        </div>
        <template v-if="preview">
          <strong>{{ date(selected.created_at) }}</strong>
          <p class="q-mt-sm">{{ t('gameSaves.summary', preview) }}</p>
          <p v-if="!changes" class="text-grey-5">{{ t('gameSaves.same') }}</p>
          <template v-else>
            <q-list class="panel q-mb-md" dense separator>
              <q-item v-for="(file, index) in preview.files" :key="index">
                <q-item-section>
                  <q-item-label class="file">{{ file.name }}</q-item-label>
                  <q-item-label caption>{{ formatFileSize(file.bytes) }}</q-item-label>
                </q-item-section>
                <q-item-section side>{{ t('gameSaves.' + file.action) }}</q-item-section>
              </q-item>
            </q-list>
            <p v-if="changes > preview.files.length">
              {{ t('gameSaves.more', { count: changes - preview.files.length }) }}
            </p>
            <p>{{ t('gameSaves.snapshot') }}</p>
            <q-btn
              color="primary"
              no-caps
              class="full-width"
              icon="mdi-restore"
              data-test="confirm-restore"
              :label="t('gameSaves.confirm')"
              :loading="pending === 'restore'"
              @click="restore"
            />
          </template>
        </template>
        <template v-else-if="state">
          <div v-if="state.busy || !state.initialized" class="notice">
            {{ t(state.busy ? 'gameSaves.busy' : 'gameSaves.not_played') }}
          </div>
          <div class="panel q-pa-md q-mb-md">
            <div class="text-subtitle1 text-weight-medium">
              {{ t('gameSaves.stored', { count: state.versions.length }) }} ·
              {{ formatFileSize(state.bytes) }}
            </div>
            <div v-if="state.detection" class="text-caption text-grey-5">
              {{ t('gameSaves.detection.' + state.detection) }}
            </div>
            <div v-if="state.last" class="text-caption text-grey-5">
              {{ t('gameSaves.last.' + state.last.action) }} · {{ date(state.last.time) }}
              <div v-if="state.last.error && !error" class="text-warning">
                {{ errorText(state.last.error) }}
              </div>
            </div>
            <q-btn
              class="full-width q-mt-md"
              color="primary"
              no-caps
              icon="mdi-content-save-outline"
              :label="t('gameSaves.backup')"
              data-test="save-now"
              :disable="blocked"
              :loading="pending === 'backup'"
              @click="send({ action: 'backup' })"
            />
            <q-separator class="q-my-md" />
            <q-toggle v-model="automatic" dense :disable="!!pending" :label="t('gameSaves.auto')" />
            <q-input
              v-model.number="keep"
              class="q-mt-md"
              type="number"
              outlined
              dense
              min="2"
              max="30"
              step="1"
              :disable="!!pending"
              :label="t('gameSaves.keep')"
              :error="!validKeep"
              hide-bottom-space
            />
            <template v-if="dirty">
              <p v-if="keep < state.keep" class="text-caption q-my-sm">{{ t('gameSaves.trim') }}</p>
              <q-btn
                no-caps
                class="full-width q-mt-sm"
                outline
                color="primary"
                :label="t('common.save')"
                :disable="!!pending || !validKeep"
                :loading="pending === 'settings'"
                @click="send({ action: 'settings', keep, automatic })"
              />
            </template>
          </div>
          <q-list v-if="state.versions.length" separator class="panel">
            <q-item
              v-for="version in state.versions"
              :key="version.version"
              clickable
              :disable="blocked"
              @click="send({ action: 'preview', version: version.version })"
            >
              <q-item-section>
                <q-item-label>{{ date(version.created_at) }}</q-item-label>
                <q-item-label caption>
                  {{ t('gameSaves.kind.' + version.kind) }} ·
                  {{ t('gameSaves.files', { count: version.files }) }} ·
                  {{ formatFileSize(version.bytes) }}
                </q-item-label>
              </q-item-section>
              <q-item-section side><q-icon name="mdi-chevron-right" /></q-item-section>
            </q-item>
          </q-list>
          <div v-else class="text-body2 text-grey-5">{{ t('gameSaves.none') }}</div>
        </template>
        <q-btn
          v-if="error && !preview"
          flat
          no-caps
          icon="mdi-reload"
          :disable="!!pending"
          :label="t('common.retry')"
          @click="send({ action: 'status' })"
        />
      </q-card-section>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { formatFileSize } from 'src/shared/composables/useMediaFormatters'
import { gameSaveAction } from './coordinatorService'

const props = defineProps({
  guid: { type: String, required: true },
  title: { type: String, required: true },
})
defineEmits(['close'])
const { t, te, locale } = useI18n()
const state = ref(null)
const automatic = ref(false)
const keep = ref(10)
const pending = ref('')
const error = ref('')
const notice = ref('')
const preview = ref(null)
const selected = computed(() =>
  state.value?.versions.find((item) => item.version === preview.value?.version),
)
const changes = computed(() => (preview.value ? preview.value.added + preview.value.replaced : 0))
const validKeep = computed(
  () => Number.isInteger(keep.value) && keep.value >= 2 && keep.value <= 30,
)
const dirty = computed(
  () => keep.value !== state.value?.keep || automatic.value !== state.value?.automatic,
)
const blocked = computed(() => !!pending.value || !!state.value?.busy || !state.value?.initialized)
const date = (value) =>
  new Date(value).toLocaleString(locale.value, { dateStyle: 'medium', timeStyle: 'medium' })
const errorText = (code) =>
  t(te('gameSaves.' + code) ? 'gameSaves.' + code : 'gameSaves.unavailable')

function back() {
  error.value = ''
  preview.value = null
}

async function send(command) {
  if (pending.value) return
  pending.value = command.action
  notice.value = ''
  error.value = ''
  try {
    const data = await gameSaveAction(props.guid, command)
    if (data.error) {
      error.value = data.error
      preview.value = null
      return
    }
    if (!state.value || command.action === 'settings' || !dirty.value) {
      automatic.value = data.automatic
      keep.value = data.keep
    }
    state.value = data
    preview.value = data.preview || null
    if (data.saved) notice.value = 'saved'
    else if (data.restored) notice.value = data.safety ? 'protected' : 'restored'
    else if (command.action === 'settings') notice.value = 'updated'
  } catch (e) {
    preview.value = null
    error.value = [403, 404].includes(e.response?.status) ? 'forbidden' : 'unavailable'
  } finally {
    pending.value = ''
  }
}

function restore() {
  if (!preview.value || !changes.value || !selected.value) return
  const { version, revision } = preview.value
  return send({ action: 'restore', version, revision, confirmed: true })
}
onMounted(() => send({ action: 'status' }))
</script>

<style scoped>
.save-dialog {
  width: min(94vw, 480px);
  max-height: 88dvh;
}
.panel,
.notice {
  border-radius: 12px;
  background: rgba(128, 128, 128, 0.1);
  border: 1px solid rgba(128, 128, 128, 0.18);
}
.notice {
  padding: 12px;
  margin-bottom: 12px;
  font-size: 0.9rem;
}
.file {
  overflow-wrap: anywhere;
}
</style>
