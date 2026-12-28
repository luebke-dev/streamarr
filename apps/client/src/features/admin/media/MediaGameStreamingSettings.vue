<template>
  <q-card
    v-if="isGame && !readCoordinator(mediaItem).managed_build"
    flat
    bordered
    class="q-mt-xl game-streaming-settings"
  >
    <q-card-section class="row items-center justify-between q-gutter-sm">
      <div class="text-h6 text-white">{{ $t('mediaDetail.gameStreaming') }}</div>
      <q-chip dense color="blue-grey-8" text-color="white">
        {{ runtimeLabel }}
      </q-chip>
    </q-card-section>

    <q-card-section class="row q-col-gutter-md items-start">
      <!-- Runtime selector: which container profile this game launches in -->
      <div class="col-12 col-md-6">
        <q-select
          v-model="runtimeChoice"
          :options="runtimeOptions"
          dense
          outlined
          dark
          clearable
          :label="$t('mediaDetail.runtime')"
          :hint="
            sharedRuntime ? $t('mediaDetail.sharedRuntimeHint') : $t('mediaDetail.runtimeHint')
          "
          :loading="loadingRuntimes"
        />
      </div>
      <!-- Optional launch target substituted into the runtime's {app_ref} -->
      <div class="col-12 col-md-6">
        <q-input
          v-model.trim="appRef"
          dense
          outlined
          dark
          clearable
          :label="$t('mediaDetail.appRef')"
          :hint="$t('mediaDetail.appRefHint')"
        />
      </div>

      <div v-if="!selected?.runner_guid && (!selected || originalImage)" class="col-12">
        <q-input
          v-model.trim="dockerImage"
          dense
          outlined
          dark
          clearable
          :label="$t('mediaDetail.dockerImage')"
          :hint="$t('mediaDetail.dockerImageOverrideHint')"
          :error="Boolean(validationError)"
          :error-message="validationError"
        />
      </div>

      <div class="col-12">
        <RunnerSettings
          v-model="gameEnv"
          :kind="fieldKind"
          :manifest="parentRunner?.manifest || selected?.manifest"
          :profile="selected?.runtime_profile"
          :inherited="{ ...parentRunner?.env, ...selected?.env }"
        />
        <q-banner
          v-if="runtime && !selected && !loadingRuntimes"
          dense
          class="bg-transparent text-warning"
          >{{ t('runner.missing') }}</q-banner
        >
      </div>
      <div class="col-12 flex justify-end">
        <q-btn
          color="primary"
          icon="mdi-content-save"
          :label="$t('common.save')"
          :loading="saving"
          :disable="Boolean(validationError) || !hasChanges || !validLimits(gameEnv)"
          @click="save"
        />
      </div>
    </q-card-section>
  </q-card>
</template>

<script setup>
import RunnerSettings from 'src/features/admin/game-runtimes/RunnerSettings.vue'
import {
  validLimits,
  gameKinds,
  gameRuntimeEnv,
  bindingFields,
  validImage,
} from 'src/features/admin/game-runtimes/runnerSettings'
import { computed, ref, watch, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { MediaTypes, updateMediaItem } from 'src/features/library/mediaApi'
import { listRuntimes } from 'src/features/admin/game-runtimes/gameRuntimesService'
import { logger } from 'src/shared/utils/logger'

const props = defineProps({
  mediaItem: {
    type: Object,
    required: true,
  },
})

const emit = defineEmits(['media-updated'])
const { t } = useI18n()
const $q = useQuasar()

const dockerImage = ref('')
const originalImage = ref('')
const runtime = ref(null)
const originalRuntime = ref(null)
const appRef = ref('')
const originalAppRef = ref('')
const saving = ref(false)

const runtimes = ref([])
const loadingRuntimes = ref(false)

const isGame = computed(() => props.mediaItem?.media_type === MediaTypes.GAMES)
const normalizedImage = computed(() =>
  selected.value?.runner_guid ? '' : normalizeDockerImage(dockerImage.value),
)
const validationError = computed(() => validateDockerImage(normalizedImage.value))

const gameEnv = ref({})
const originalEnv = ref('{}')
const selected = computed(() =>
  runtimes.value.find((r) => r.name === runtime.value || r.guid === runtime.value),
)
const parentRunner = computed(() =>
  runtimes.value.find((row) => row.guid === selected.value?.runner_guid),
)
const sharedRuntime = computed(() => selected.value?.state_scope === 'user')

const protonMode = computed(
  () => (gameEnv.value.STREAMARR_GE_PROTON ?? selected.value?.env?.STREAMARR_GE_PROTON) === '1',
)
const runtimeOptions = computed(() =>
  runtimes.value
    .filter((r) => r.available !== false || r === selected.value)
    .flatMap((r) =>
      gameKinds(r).map((kind) => ({
        label: [
          r.launcher_title ||
            {
              'proton-game': 'GE-Proton',
              'linux-game': t('runner.native'),
              'wine-game': 'Wine',
            }[kind] ||
            r.name,
          r.launcher && t('adminLibrary.allowedLaunchers'),
          r.available === false && t('adminRuntimes.inactive'),
          r.state_scope === 'user' && t('adminRuntimes.scope.user'),
        ]
          .filter(Boolean)
          .join(' · '),
        value: [r.guid || r.name, kind].join('/'),
        row: r,
        kind,
      })),
    ),
)

const runtimeChoice = computed({
  get: () =>
    runtimeOptions.value.find(
      ({ row, kind }) =>
        row === selected.value &&
        (!['linux-game', 'proton-game'].includes(kind) ||
          (kind === 'proton-game') === protonMode.value),
    ) || null,
  set: (choice) => {
    runtime.value = choice?.row.name || null
    const kind = choice?.row.runner_guid ? fieldKind.value : choice?.kind
    gameEnv.value = gameRuntimeEnv(gameEnv.value, kind, choice?.row.env)
  },
})
const fieldKind = computed(() => {
  const row = selected.value
  if (row?.launcher === 'steam') return 'steam-game'
  if (row?.runner_guid) return bindingFields(row.launcher, parentRunner.value?.kind)
  return runtimeChoice.value?.kind || row?.kind
})
const runtimeLabel = computed(
  () => runtimeChoice.value?.label || runtime.value || t('mediaDetail.defaultRuntime'),
)

const hasChanges = computed(
  () =>
    normalizedImage.value !== originalImage.value ||
    (runtime.value || '') !== (originalRuntime.value || '') ||
    appRef.value !== originalAppRef.value ||
    JSON.stringify(gameEnv.value) !== originalEnv.value,
)

watch(
  () => props.mediaItem,
  (mediaItem) => {
    const gameConfig = readCoordinator(mediaItem)
    dockerImage.value = normalizeDockerImage(gameConfig.docker_image)
    originalImage.value = dockerImage.value
    runtime.value = gameConfig.profile || null
    originalRuntime.value = runtime.value
    appRef.value = String(gameConfig.app_ref || '').trim()
    originalAppRef.value = appRef.value
    gameEnv.value = { ...(gameConfig.env || {}) }
    originalEnv.value = JSON.stringify(gameEnv.value)
  },
  { immediate: true },
)

onMounted(loadRuntimes)

async function loadRuntimes() {
  loadingRuntimes.value = true
  try {
    runtimes.value = await listRuntimes()
  } catch (error) {
    // Non-fatal: the select just shows no preset options (raw value kept).
    logger.warn('Could not load game runtimes:', error)
  } finally {
    loadingRuntimes.value = false
  }
}

function normalizeDockerImage(value) {
  return String(value || '').trim()
}

function parseExtraData(mediaItem) {
  const raw = mediaItem?.extra_data
  if (!raw) return {}
  if (typeof raw === 'object' && !Array.isArray(raw)) return { ...raw }
  if (typeof raw !== 'string') return {}
  try {
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {}
  } catch {
    return {}
  }
}

function readCoordinator(mediaItem) {
  const extraData = parseExtraData(mediaItem)
  const gameConfig = extraData.coordinator
  if (gameConfig && typeof gameConfig === 'object' && !Array.isArray(gameConfig)) return gameConfig
  // Legacy flat key.
  if (extraData.coordinator_docker_image) {
    return { docker_image: extraData.coordinator_docker_image }
  }
  return {}
}

function validateDockerImage(image) {
  return validImage(image) ? '' : t('adminRuntimes.invalidDockerImage')
}

async function save() {
  const image = normalizedImage.value
  if (validateDockerImage(image)) return

  saving.value = true
  try {
    const extraData = parseExtraData(props.mediaItem)
    const existing =
      extraData.coordinator &&
      typeof extraData.coordinator === 'object' &&
      !Array.isArray(extraData.coordinator)
        ? { ...extraData.coordinator }
        : {}

    setOrDelete(existing, 'docker_image', image)
    setOrDelete(existing, 'profile', runtime.value || '')
    setOrDelete(existing, 'app_ref', appRef.value)
    if (Object.keys(gameEnv.value).length) existing.env = { ...gameEnv.value }
    else delete existing.env

    if (Object.keys(existing).length > 0) {
      extraData.coordinator = existing
    } else {
      delete extraData.coordinator
    }
    delete extraData.coordinator_docker_image

    const updated = await updateMediaItem(props.mediaItem.guid, {
      extra_data: Object.keys(extraData).length > 0 ? extraData : null,
    })
    originalImage.value = image
    originalRuntime.value = runtime.value
    originalAppRef.value = appRef.value
    originalEnv.value = JSON.stringify(gameEnv.value)
    $q.notify({ type: 'positive', message: t('mediaDetail.streamingSettingsSaved') })
    emit('media-updated', updated)
  } catch {
    $q.notify({ type: 'negative', message: t('mediaDetail.streamingSettingsSaveFailed') })
  } finally {
    saving.value = false
  }
}

function setOrDelete(obj, key, value) {
  const v = String(value || '').trim()
  if (v) obj[key] = v
  else delete obj[key]
}
</script>

<style scoped>
.game-streaming-settings {
  background: rgba(18, 24, 34, 0.72);
  border-color: rgba(255, 255, 255, 0.12);
}
</style>
