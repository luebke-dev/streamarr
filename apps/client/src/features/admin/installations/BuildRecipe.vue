<template>
  <q-expansion-item
    header-class="q-px-none"
    icon="mdi-file-document-check-outline"
    :label="t('installations.recipe')"
    :caption="job.draft?.executable || job.plan.main?.executable || job.plan.image"
  >
    <dl class="q-mt-none">
      <template v-for="[key, value] in fields" :key="key">
        <dt class="text-caption text-grey-5">{{ t('installations.' + key) }}</dt>
        <dd class="q-ml-none q-mb-xs">
          <code dir="ltr">{{ value }}</code>
        </dd>
      </template>
    </dl>
  </q-expansion-item>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { formatFileSize } from 'src/shared/composables/useMediaFormatters'
import { runnerName } from './buildForms'
const props = defineProps({ job: { type: Object, required: true } })
const { t } = useI18n()
const fields = computed(() => {
  const { plan: p, draft: d, approved_steps: steps } = props.job
  const values = {
    runner: [runnerName(p.runner, p.wine_version || p.proton_version), p.image, p.runner_pin]
      .filter(Boolean)
      .join('\n'),
    runtimePackages: p.packages,
    attempt: props.job.attempt,
    components: p.components,
    required: p.required,
    before: p.before,
    setupFile: p.main,
    reviewed: steps,
    program: d?.executable,
    cwd: d?.working,
    commandArguments: d?.arguments,
    initialize: d?.initialize,
    workspace: d ? String(d.workspace) : null,
    saves: d?.saves,
    mods: d?.mods,
    writable: d?.writable,
    writableSize: d?.writable?.length ? formatFileSize(props.job.writable_bytes) : null,
    options: d && Object.fromEntries(Object.entries(d.options || {}).filter(([, v]) => v != null)),
  }
  return Object.entries(values)
    .filter(([, v]) => v && (typeof v === 'string' || Object.keys(v).length))
    .map(([key, v]) => [key, typeof v === 'string' ? v : JSON.stringify(v, null, 2)])
})
</script>
