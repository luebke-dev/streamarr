<template>
  <q-form class="q-gutter-y-md" @submit="emit('action', 'test', testRequest(draft))">
    <div>
      <div class="text-subtitle1">{{ t('installations.profile') }}</div>
      <div class="text-caption text-grey-5">{{ t('installations.testHint') }}</div>
    </div>
    <BuildSuggestion
      v-if="suggestions"
      :job="job"
      :busy="busy"
      @apply="draft = { ...draft, ...$event.program }"
    />
    <ProgramFields :programs="files" v-model="draft" />
    <q-toggle v-model="draft.workspace" :label="t('installations.workspace')" />
    <template v-if="draft.workspace">
      <p class="text-caption text-grey-5">{{ t('installations.privateHint') }}</p>
      <StringList v-model="draft.saves" :label="t('installations.saves')" />
      <StringList v-model="draft.mods" :label="t('installations.mods')" />
      <div>
        <StringList v-model="draft.writable" :label="t('installations.writable')" />
        <p class="text-caption text-grey-5 q-mb-none">{{ t('installations.writableHint') }}</p>
      </div>
    </template>
    <SetupSteps v-model="draft.initialize" :programs="files" personal />
    <RunnerSettings
      v-if="job.plan.runner !== 'linux'"
      v-model="draft.options"
      :kind="job.plan.runner + '-game'"
      profile="gow-app"
      :allowed-options="['DXVK_ENABLE_NVAPI', 'WINEESYNC', 'WINEFSYNC', 'DXVK_FRAME_RATE']"
    />
    <div class="row justify-end">
      <q-btn
        type="submit"
        unelevated
        no-caps
        color="primary"
        icon="mdi-play-circle-outline"
        :loading="busy"
        :disable="!draft.executable"
        :label="t('installations.action.test')"
      />
    </div>
  </q-form>
</template>
<script setup>
import { ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import RunnerSettings from 'src/features/admin/game-runtimes/RunnerSettings.vue'
import { newDraft, programs, testRequest } from './buildForms'
import ProgramFields from './ProgramFields.vue'
import BuildSuggestion from './BuildSuggestion.vue'
import StringList from './StringList.vue'
import SetupSteps from './SetupSteps.vue'
const props = defineProps({
  job: { type: Object, required: true },
  busy: Boolean,
  suggestions: Boolean,
})
const { t } = useI18n()
const emit = defineEmits(['action'])
const files = computed(() => programs(props.job.output, props.job.plan.runner))
const draft = ref(newDraft(props.job))
</script>
