<template>
  <q-card dark flat bordered class="full-height">
    <q-card-section>
      <h2 class="text-h6 q-mt-none">
        <q-icon name="mdi-cloud-lock-outline" class="q-mr-sm" />{{ t('cloud.backups') }}
      </h2>
      <p class="text-grey-5">
        {{ t(state.plan === 'base' ? 'cloud.baseBackups' : 'cloud.backupsHint') }}
      </p>
      <q-banner v-if="message" dense rounded role="status" class="bg-grey-10 q-mb-sm">{{
        t('cloud.' + message, { file })
      }}</q-banner>
      <q-btn
        v-if="state.daily"
        flat
        no-caps
        color="warning"
        :disable="busy"
        :label="t('cloud.stop')"
        @click="execute('stop')"
      />
      <template v-if="state.backups || items.length">
        <q-input
          v-model="key"
          :type="visible ? 'text' : 'password'"
          autocomplete="off"
          :label="t('cloud.recovery')"
          outlined
          dense
          :disable="busy"
          clearable
        >
          <template #append
            ><q-btn
              round
              flat
              dense
              :aria-label="t('cloud.reveal')"
              :icon="visible ? 'mdi-eye-off' : 'mdi-eye'"
              @click="visible = !visible"
          /></template>
        </q-input>
        <div class="row q-gutter-xs q-mt-xs">
          <q-btn
            flat
            no-caps
            :disable="busy || !!key"
            :label="t('cloud.generate')"
            @click="execute('key')"
          />
          <q-btn
            flat
            no-caps
            :disable="busy || !valid"
            :label="t('cloud.saveKey')"
            @click="saveKey"
          />
        </div>
        <p class="text-caption text-grey-5">{{ t('cloud.keyHint') }}</p>
        <div v-if="state.backups" class="row q-gutter-xs">
          <q-btn
            v-for="action in state.daily ? ['create'] : ['create', 'daily']"
            :key="action"
            no-caps
            :outline="action === 'daily'"
            color="primary"
            :disable="busy || !valid"
            :label="t('cloud.' + action)"
            @click="confirm(action)"
          />
        </div>
        <q-linear-progress v-if="busy" indeterminate class="q-mt-sm" />
        <q-list separator class="q-mt-sm">
          <q-item v-for="item in items" :key="item.id" class="q-px-none">
            <q-item-section>
              <q-item-label>{{
                new Date(item.created * 1000).toLocaleString(locale)
              }}</q-item-label>
              <q-item-label caption>{{ formatFileSize(item.size) }}</q-item-label>
            </q-item-section>
            <q-item-section side>
              <div>
                <q-btn
                  flat
                  round
                  icon="mdi-restore"
                  :aria-label="t('cloud.recover')"
                  :disable="!valid || busy"
                  @click="confirm('recover', item.id)"
                  ><q-tooltip>{{ t('cloud.recover') }}</q-tooltip></q-btn
                >
                <q-btn
                  flat
                  round
                  icon="mdi-delete-outline"
                  :aria-label="t('cloud.delete')"
                  :disable="busy"
                  @click="confirm('delete', item.id)"
                />
              </div>
            </q-item-section>
          </q-item>
        </q-list>
      </template>
    </q-card-section>
  </q-card>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { useQuasar, exportFile } from 'quasar'
import { useI18n } from 'vue-i18n'
import { cloudBackup } from 'src/features/admin/link/cloudService'
import { formatFileSize } from 'src/shared/composables/useMediaFormatters'

const props = defineProps({ state: { type: Object, required: true } })
const emit = defineEmits(['refresh'])
const { t, locale } = useI18n()
const $q = useQuasar()
const key = ref('')
const items = ref([])
const visible = ref(false)
const busy = ref(false)
const message = ref('')
const file = ref('')
const valid = computed(() => /^[a-zA-Z0-9_-]{43}$/.test(key.value || ''))
function saveKey() {
  if (exportFile('streamarr-recovery.txt', key.value, 'text/plain') !== true)
    message.value = 'keyHint'
}
function confirm(action, id) {
  $q.dialog({
    title: t('cloud.' + action),
    message: t('cloud.' + action + 'Hint'),
    cancel: true,
  }).onOk(() => execute(action, id))
}
async function execute(action, id) {
  if (busy.value) return
  busy.value = true
  message.value = ''
  try {
    const command = { action, id }
    if (['create', 'daily', 'recover'].includes(action)) command.key = key.value
    const result = await cloudBackup(command)
    if (action === 'key') {
      key.value = result.key
      visible.value = true
      return
    }
    if (action !== 'list') {
      if (action !== 'delete') {
        key.value = ''
        visible.value = false
      }
      file.value = result.file || ''
      message.value = action === 'recover' ? 'staged' : 'saved'
      emit('refresh')
    }
    if (action !== 'stop')
      items.value = (action === 'list' ? result : await cloudBackup({ action: 'list' })).items
  } catch (error) {
    message.value =
      error.response?.status === 409 && action === 'recover' ? 'existingDump' : 'backupError'
  } finally {
    busy.value = false
  }
}
watch(
  () => props.state.backups || props.state.plan === 'base',
  (enabled) => {
    if (enabled) void execute('list')
    else {
      items.value = []
      key.value = ''
      visible.value = false
    }
  },
  { immediate: true },
)
</script>
