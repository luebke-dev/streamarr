<template>
  <div v-if="job.archives?.length" class="row q-gutter-sm items-center q-mb-md">
    <q-select
      v-model="archive"
      dense
      outlined
      class="col-12 col-sm"
      :label="t('installations.archive')"
      :options="job.archives"
      :disable="busy"
    />
    <q-btn
      no-caps
      icon="mdi-folder-zip-outline"
      color="primary"
      :label="t('installations.action.unpack')"
      :disable="busy || !archive"
      @click="emit('action', 'unpack', { archive })"
    />
    <div class="col-12 text-caption text-grey-5">{{ t('installations.unpackHint') }}</div>
  </div>
  <q-form class="q-gutter-y-md" @submit="ready && emit('action', 'stage', stageRequest(plan))">
    <div v-if="job.package.missing.length" class="text-warning">
      {{ t('installations.errors.missing_volume') }}
      <div v-for="name in job.package.missing" :key="name">{{ name }}</div>
    </div>
    <template v-if="job.package.programs.length">
      <div v-if="!engines.length || !options.hosts.length" class="text-warning">
        {{
          t(
            engines.length
              ? 'installations.errors.host_unavailable'
              : 'installations.errors.runner_unavailable',
          )
        }}
      </div>
      <BuildSuggestion
        v-if="options.suggestions && engines.length"
        :job="job"
        :busy="busy"
        @apply="useSuggestion"
      />
      <q-select
        outlined
        dense
        v-model="plan.method"
        emit-value
        map-options
        :options="methods"
        :label="t('installations.method')"
      />
      <div class="row q-col-gutter-x-md q-gutter-y-md q-mt-none">
        <q-select
          class="col-12 col-sm-6"
          outlined
          dense
          emit-value
          map-options
          v-model="plan.runner"
          :options="engines"
          :label="t('installations.runner')"
        />
        <q-select
          class="col-12 col-sm-6"
          outlined
          dense
          emit-value
          map-options
          v-model="plan.host"
          :options="hosts"
          :disable="!hosts.length"
          option-label="name"
          option-value="id"
          :label="t('installations.host')"
        />
        <q-select
          v-if="plan.runner === 'proton'"
          v-model="plan.proton_version"
          class="col-12 col-sm-6"
          dense
          outlined
          :options="selected?.versions || []"
          :label="t('installations.protonVersion')"
        />
        <WineVersionSelect
          v-if="plan.runner === 'wine' && selected?.versions?.length"
          v-model="plan.wine_version"
          class="col-12 col-sm-6"
          :versions="selected.versions"
        />
        <q-input
          outlined
          dense
          class="col-12 col-sm-6"
          v-model.trim="plan.edition"
          maxlength="100"
          required
          :label="t('installations.edition')"
        />
        <q-input
          outlined
          dense
          class="col-12 col-sm-6"
          v-if="installer"
          type="number"
          step="0.1"
          :min="0.1"
          :max="1024"
          v-model.number="plan.space"
          required
          :label="t('installations.space')"
        />
      </div>
      <div class="text-caption text-grey-5">
        <div v-if="plan.runner === 'proton'">{{ t('installations.protonHint') }}</div>
        <div class="ellipsis">
          {{ selected?.image }}<q-tooltip>{{ selected?.image }}</q-tooltip>
        </div>
      </div>
      <q-select
        v-if="job.package.components.length"
        v-model="plan.components"
        :options="job.package.components"
        outlined
        multiple
        use-chips
        :max-values="100"
        :label="t('installations.components')"
      />
      <StringList v-model="plan.required" :label="t('installations.required')" :limit="512" />
      <template v-if="installer">
        <ProgramFields v-model="plan.main" :programs="files" setup />
        <SetupSteps v-model="plan.before" :programs="files" />
        <div v-if="options.agent">
          <q-toggle v-model="plan.agent" :label="t('installations.useAgent')" />
          <p v-if="plan.agent" class="text-warning text-caption">
            {{ t('installations.sharingConsent') }}
          </p>
        </div>
      </template>
      <div v-if="!files.length" class="text-warning">
        {{ t('installations.errors.archive_requires_extraction') }}
      </div>
      <q-banner rounded class="bg-grey-10">
        <div class="text-caption q-mb-xs">{{ t('installations.trustNotice') }}</div>
        <q-checkbox v-model="plan.trusted" :label="t('installations.trustSource')" />
        <q-checkbox v-model="plan.verified_list" :label="t('installations.trustFiles')" />
      </q-banner>
    </template>
    <div v-else-if="!job.archives?.length" class="text-warning">
      {{ t('installations.errors.archive_requires_extraction') }}
    </div>
    <div class="row items-center justify-between q-gutter-y-sm">
      <q-btn
        flat
        no-caps
        icon="mdi-file-check-outline"
        :label="t(job.archive ? 'installations.resetPackage' : 'installations.action.refresh')"
        :disable="busy"
        @click="emit('action', 'refresh')"
      />
      <q-btn
        v-if="job.package.programs.length"
        type="submit"
        unelevated
        no-caps
        color="primary"
        icon="mdi-package-down"
        :label="t('installations.action.stage')"
        :loading="busy"
        :disable="!ready"
      />
    </div>
  </q-form>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  compatibleHosts,
  newPlan,
  program,
  programs,
  runnerName,
  stageRequest,
  suggest,
  versionDefaults,
} from './buildForms'
import WineVersionSelect from '../game-runtimes/WineVersionSelect.vue'
import ProgramFields from './ProgramFields.vue'
import BuildSuggestion from './BuildSuggestion.vue'
import StringList from './StringList.vue'
import SetupSteps from './SetupSteps.vue'
const props = defineProps({
  job: { type: Object, required: true },
  options: { type: Object, required: true },
  busy: Boolean,
})
const emit = defineEmits(['action'])
const { t } = useI18n()
const archive = ref('')
watch(
  () => props.job.archives,
  (choices) => {
    if (!choices?.includes(archive.value)) archive.value = choices?.length === 1 ? choices[0] : ''
  },
  { immediate: true },
)
const plan = ref(newPlan(props.job, props.options))
const installer = computed(() => plan.value.method === 'installer')
const methods = computed(() =>
  ['portable', 'installer'].map((value) => ({ value, label: t('installations.' + value) })),
)
const engines = computed(() =>
  props.options.runners.map((r) => ({ value: r.id, label: runnerName(r.id) })),
)
const selected = computed(() => props.options.runners.find((r) => r.id === plan.value.runner))
const hosts = computed(() => compatibleHosts(props.options, selected.value))
const files = computed(() => programs(props.job.package, plan.value.runner))
const ready = computed(
  () =>
    plan.value.trusted &&
    plan.value.verified_list &&
    !!selected.value &&
    hosts.value.some((host) => host.id === plan.value.host) &&
    (plan.value.runner !== 'proton' ||
      selected.value.versions?.includes(plan.value.proton_version)) &&
    (plan.value.runner !== 'wine' ||
      !selected.value.versions?.length ||
      selected.value.versions.includes(plan.value.wine_version)) &&
    !props.job.package.missing.length &&
    files.value.length > 0 &&
    (!installer.value || files.value.includes(plan.value.main.executable)),
)
watch(
  () => plan.value.runner,
  (runner) => {
    Object.assign(plan.value, versionDefaults(selected.value))
    if (!hosts.value.some((host) => host.id === plan.value.host)) {
      plan.value.host = hosts.value[0]?.id || ''
    }
    plan.value.main = { ...program(), executable: suggest(props.job.package, runner, true) }
    plan.value.before = []
  },
  { immediate: true, flush: 'sync' },
)

function useSuggestion({ role, runner, program: pick }) {
  plan.value.runner = runner
  plan.value.method = role
  if (role === 'installer') plan.value.main = pick
  plan.value.trusted = false
  plan.value.verified_list = false
}
// File and command approval only covers the choices on screen.
watch(
  () =>
    JSON.stringify({
      ...plan.value,
      verified_list: false,
      trusted: false,
      revision: props.job.version,
    }),
  () => {
    plan.value.verified_list = false
    plan.value.trusted = false
  },
)
</script>
