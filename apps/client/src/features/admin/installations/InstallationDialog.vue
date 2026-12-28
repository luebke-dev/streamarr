<template>
  <q-card class="installation column no-wrap">
    <q-toolbar>
      <q-toolbar-title class="text-subtitle1 text-weight-medium">{{
        job?.game_title || t('installations.title')
      }}</q-toolbar-title>
      <q-btn round flat icon="mdi-close" :aria-label="t('common.close')" v-close-popup />
    </q-toolbar>
    <q-linear-progress v-if="!job && !error" indeterminate />
    <q-banner v-if="error" class="text-warning bg-grey-10" role="alert">{{ error }}</q-banner>
    <q-card-section v-if="job" class="col scroll q-pt-xs">
      <div class="row items-center no-wrap q-gutter-x-sm">
        <q-icon size="lg" :name="phaseIcon(phase)" :color="job.reason ? 'warning' : 'primary'" />
        <div class="col">
          <div class="text-subtitle1 text-weight-medium" role="status">
            {{ t('installations.phase.' + phase) }}
          </div>
          <div class="text-caption text-grey-5">{{ job.edition }} · {{ job.release }}</div>
        </div>
      </div>
      <div class="q-mt-sm">
        <span>{{
          stores[job.source] ||
          t(job.source === 'download' ? 'installations.download' : 'installations.local')
        }}</span>
        <span v-if="stores[job.source]"> · {{ job.product }}</span>
        <span v-if="job.host"> · {{ job.host }}</span>
        <span v-if="job.plan.runner">
          ·
          {{ runnerName(job.plan.runner, job.plan.wine_version || job.plan.proton_version) }}</span
        >
      </div>
      <div v-if="job.reason && !error" class="text-warning q-mt-sm" role="alert">
        {{ message(t, job.reason) }}
      </div>
      <div class="q-mt-sm text-caption">
        {{ t('installations.free', { space: formatFileSize(job.free) }) }}
      </div>
      <div v-if="job.archive" class="row items-start q-gutter-sm q-mt-sm">
        <q-icon name="mdi-folder-zip-outline" size="sm" />
        <span class="col text-caption text-break">{{ job.archive }}</span>
      </div>
      <BuildFiles section="package" :job="job" />
      <BuildFiles v-if="job.output.count" section="output" :job="job" />
      <BuildRecipe v-if="job.plan.runner" :job="job" />
      <q-separator class="q-my-md" />
      <div v-if="job.session" class="q-gutter-y-sm q-mb-md">
        <div v-if="job.report">
          {{ t('installations.state.' + job.report) }}
          <span v-if="job.work"> · {{ formatFileSize(job.work.bytes) }}</span>
        </div>
        <div v-if="job.agent" class="text-caption">
          {{ t('installations.steps', { n: job.steps || 0 }) }}
        </div>
        <div v-if="phase === 'manual'">
          {{ t('installations.target', { path: job.destination }) }}
        </div>
        <p v-if="!job.owns_session" class="text-warning">{{ t('installations.otherAdmin') }}</p>
        <div class="row q-gutter-sm">
          <q-btn
            v-if="connectable"
            color="primary"
            unelevated
            no-caps
            icon="mdi-monitor"
            :label="t('installations.view')"
            :disable="busy"
            @click="viewing = true"
          />
          <q-btn
            v-else-if="phase !== 'stopping'"
            outline
            no-caps
            icon="mdi-hand-back-right-outline"
            :label="t('installations.action.takeover')"
            :disable="busy"
            @click="request('takeover')"
          />
          <q-btn
            v-if="phase === 'manual' && connectable"
            color="primary"
            no-caps
            outline
            :label="t('installations.action.finish')"
            :disable="busy || job.report !== 'finished'"
            @click="request('finish')"
          />
        </div>
      </div>
      <StageBuild
        v-if="phase === 'waiting'"
        :key="job.attempt + ':' + (job.archive || '')"
        :job="job"
        :busy="busy"
        :options="options"
        @action="request"
      />
      <template v-else-if="phase === 'prepared' && !job.plan.automatic">
        <p>{{ t('installations.target', { path: job.destination }) }}</p>
        <p v-if="job.plan.agent" class="text-warning">{{ t('installations.sharingConsent') }}</p>
        <q-btn
          color="primary"
          no-caps
          unelevated
          icon="mdi-play"
          :disable="busy"
          :label="t('installations.action.start')"
          @click="request('start')"
        />
      </template>
      <ReviewAction
        v-else-if="job.operation || job.proposal"
        :job="job"
        :busy="busy"
        @action="request"
      />
      <BuildProfile
        :suggestions="options.suggestions"
        v-else-if="phase === 'draft' && !job.plan.automatic"
        :job="job"
        :busy="busy"
        @action="request"
      />
      <template
        v-else-if="['testing', 'tested', 'review', 'published', 'superseded'].includes(phase)"
      >
        <div class="row items-center q-gutter-x-sm q-mb-sm">
          <q-icon
            name="mdi-check-circle-outline"
            :color="job.checks === 2 ? 'positive' : 'primary'"
            size="sm"
          />
          <span>{{ t('installations.checks', { n: job.checks }) }}</span>
        </div>
        <p v-if="['testing', 'tested'].includes(phase)" class="text-caption">
          {{ t('installations.testHint') }}
        </p>
        <div
          class="row q-gutter-sm q-mb-sm"
          v-if="connectable || phase === 'review' || (phase === 'tested' && !job.plan.automatic)"
        >
          <q-btn
            v-if="phase !== 'review'"
            color="primary"
            unelevated
            no-caps
            :disable="busy"
            :label="t('installations.action.' + (phase === 'testing' ? 'confirm_test' : 'test'))"
            @click="request(phase === 'testing' ? 'confirm_test' : 'test')"
          />
          <q-btn
            no-caps
            flat
            :disable="busy"
            :label="t('installations.action.reject_test')"
            @click="request('reject_test')"
          />
        </div>
        <BuildSharing
          v-if="['review', 'published', 'superseded'].includes(phase)"
          :key="phase + ':' + job.version"
          :job="job"
          :options="options"
          :busy="busy"
          @action="request"
        />
      </template>
      <div v-else-if="!job.session && !job.can_retry && phase !== 'cleanup_failed'">
        <q-linear-progress indeterminate />
      </div>
      <template v-if="canAutomate || job.automatic_build === job.id">
        <q-separator class="q-my-md" />
        <q-toggle
          :model-value="job.automatic_build === job.id"
          :disable="busy"
          :label="t('installations.automatic')"
          @update:model-value="request($event ? 'autoOn' : 'autoOff')"
        />
        <div class="text-caption text-grey-5">{{ t('installations.automaticHint') }}</div>
      </template>
      <div class="row q-gutter-sm q-mt-md">
        <q-btn
          v-if="job.can_retry || phase === 'cleanup_failed'"
          outline
          no-caps
          :disable="busy"
          :label="t('installations.action.' + (job.can_retry ? 'retry' : 'retry_cleanup'))"
          @click="request(job.can_retry ? 'retry' : 'retry_cleanup')"
        />
        <q-space />
        <q-btn
          v-if="job.can_cancel"
          flat
          color="negative"
          no-caps
          :disable="busy"
          :label="t('installations.action.cancel')"
          @click="request('cancel')"
        />
        <q-btn
          v-if="['published', 'superseded'].includes(phase)"
          flat
          color="negative"
          no-caps
          :disable="busy || job.seats > 0"
          :label="t('installations.action.uninstall')"
          @click="request('uninstall')"
        />
      </div>
    </q-card-section>
    <InstallationStream
      v-if="viewing && connectable"
      :key="connection"
      :job="job"
      @close="viewing = false"
      @retry="connection++"
    />
  </q-card>
</template>
<script setup>
import { computed, defineAsyncComponent, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { formatFileSize } from 'src/shared/composables/useMediaFormatters'
import { phaseIcon, runnerName, stores } from './buildForms'
import { message } from './installationService'
import { useInstallation } from './useInstallation'
import BuildFiles from './BuildFiles.vue'
import BuildRecipe from './BuildRecipe.vue'
import StageBuild from './StageBuild.vue'
import BuildProfile from './BuildProfile.vue'
import BuildSharing from './BuildSharing.vue'
import ReviewAction from './ReviewAction.vue'
const InstallationStream = defineAsyncComponent(() => import('./InstallationStream.vue'))
const props = defineProps({ id: { type: String, required: true } })
const emit = defineEmits(['updated'])
const { t } = useI18n()
const connection = ref(0)
const { job, options, busy, error, viewing, connectable, request } = useInstallation(props.id, () =>
  emit('updated'),
)
const phase = computed(() => job.value?.phase)
const canAutomate = computed(
  () =>
    options.value?.automatic &&
    job.value?.plan.method === 'installer' &&
    ['review', 'published'].includes(phase.value),
)
</script>
<style scoped>
.installation {
  width: 44rem;
  max-width: 96vw;
  overflow-wrap: anywhere;
}
.installation :deep(code) {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 0.85em;
}
@media (max-width: 599px) {
  .installation {
    max-width: 100vw;
    padding-block: env(safe-area-inset-top) env(safe-area-inset-bottom);
  }
}
</style>
