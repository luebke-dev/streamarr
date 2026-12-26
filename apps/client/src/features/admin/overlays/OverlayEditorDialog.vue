<template>
  <q-dialog :model-value="true" :maximized="$q.screen.lt.md" @hide="$emit('close')">
    <q-card dark style="width: 1000px; max-width: 100vw">
      <q-card-section class="row items-center">
        <div class="text-h6 col">
          {{ t(template.guid ? 'adminOverlays.editTemplate' : 'adminOverlays.addTemplate') }}
        </div>
        <q-btn flat round icon="mdi-close" :aria-label="t('common.close')" v-close-popup />
      </q-card-section>
      <q-card-section class="q-pt-none">
        <div class="row q-col-gutter-md">
          <div class="col-12 col-md-7">
            <q-form ref="editor" @submit.prevent="save" class="q-gutter-md">
              <q-input
                outlined
                dark
                dense
                v-model="form.name"
                :label="$t('adminOverlays.fields.name')"
                :rules="[(v) => !!v || $t('common.required')]"
              />
              <q-input
                outlined
                dark
                dense
                v-model="form.description"
                :label="$t('adminOverlays.fields.description')"
                type="textarea"
                autogrow
              />

              <div class="row q-col-gutter-md">
                <q-select
                  outlined
                  dark
                  dense
                  class="col-12 col-sm"
                  v-model="form.media_scope"
                  :options="scopes"
                  emit-value
                  map-options
                  :label="$t('adminOverlays.fields.mediaScope')"
                />
                <q-select
                  outlined
                  dark
                  dense
                  class="col-12 col-sm"
                  v-model="form.target"
                  :options="targets"
                  emit-value
                  map-options
                  :label="$t('adminOverlays.fields.target')"
                />
                <q-input
                  outlined
                  dark
                  dense
                  class="col-12 col-sm"
                  v-model.number="form.z_order"
                  type="number"
                  :label="$t('adminOverlays.fields.zOrder')"
                />
              </div>

              <q-expansion-item
                :label="$t('adminOverlays.fields.condition')"
                icon="mdi-filter-variant"
                default-opened
                header-class="text-primary"
                dark
              >
                <div class="q-pt-md">
                  <q-toggle
                    v-model="conditionEnabled"
                    :label="$t('adminOverlays.conditionEnable')"
                    color="primary"
                    class="q-mb-md"
                    @update:model-value="onConditionEnabledChange"
                  />
                  <ConditionTreeEditor v-if="conditionEnabled" v-model="form.condition" />
                  <div v-else class="text-grey-6 text-caption">
                    {{ $t('adminOverlays.conditionDisabled') }}
                  </div>
                </div>
              </q-expansion-item>

              <q-expansion-item
                :label="$t('adminOverlays.fields.elements')"
                icon="mdi-format-list-bulleted-square"
                default-opened
                header-class="text-primary"
                dark
              >
                <div class="q-pt-md">
                  <OverlayElementsEditor v-model="form.elements" />
                </div>
              </q-expansion-item>

              <q-toggle
                v-model="form.enabled"
                :label="$t('adminOverlays.fields.enabled')"
                color="primary"
              />
            </q-form>
          </div>

          <!-- Live preview pane -->
          <div class="col-12 col-md-5">
            <div class="text-subtitle2 q-mb-sm">{{ $t('adminOverlays.preview') }}</div>
            <q-input
              outlined
              dark
              dense
              v-model="previewMediaGuid"
              :label="$t('adminOverlays.previewMediaGuid')"
              clearable
              :debounce="400"
            />
            <div class="q-mt-sm preview-frame">
              <ArtworkImage
                v-if="previewSrc"
                eager
                :src="previewSrc"
                :alt="$t('adminOverlays.preview')"
                class="full-width"
                @error="previewError = t('adminOverlays.previewFailed')"
              />
              <div v-else class="text-grey-6 q-pa-md">
                {{ $t('adminOverlays.previewHint') }}
              </div>
            </div>
            <div v-if="previewError" class="text-negative text-caption q-mt-xs">
              {{ previewError }}
            </div>
          </div>
        </div>
      </q-card-section>

      <q-card-actions align="right" class="q-pa-md">
        <q-btn flat v-close-popup :label="t('common.cancel')" />
        <q-btn
          color="primary"
          unelevated
          :loading="saving"
          :label="t('common.save')"
          @click="editor.submit()"
        />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { computed, ref, toRaw, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import ArtworkImage from 'src/features/library/artwork/ArtworkImage.vue'
import { isMediaGuid } from 'src/shared/utils/posterUrls'
import ConditionTreeEditor from './ConditionTreeEditor.vue'
import OverlayElementsEditor from './OverlayElementsEditor.vue'
import { createOverlayTemplate, updateOverlayTemplate, overlayPreviewUrl } from './overlayService'
const props = defineProps({ template: { type: Object, required: true }, scopes: Array })
const emit = defineEmits(['close', 'saved'])
const { t } = useI18n()
const $q = useQuasar()
const targets = computed(() =>
  ['POSTER', 'BACKDROP'].map((value) => ({ value, label: t('adminOverlays.targets.' + value) })),
)
const editor = ref(null)
const saving = ref(false)
const form = ref({
  name: '',
  description: '',
  target: 'POSTER',
  condition: null,
  elements: [],
  z_order: 0,
  enabled: true,
  ...structuredClone(toRaw(props.template)),
})
const conditionEnabled = ref(!!form.value.condition)
const previewMediaGuid = ref('')
const previewError = ref('')
const previewSrc = computed(() =>
  isMediaGuid(previewMediaGuid.value)
    ? overlayPreviewUrl(previewMediaGuid.value, form.value.target)
    : null,
)
watch([previewMediaGuid, () => form.value.target], () => {
  previewError.value =
    previewMediaGuid.value && !previewSrc.value ? t('adminOverlays.previewGuidInvalid') : ''
})
function onConditionEnabledChange(enabled) {
  form.value.condition = enabled ? { all: [{ field: 'has_files', op: 'truthy' }] } : null
}
async function save() {
  if (saving.value) return
  const { name, description, media_scope, target, condition, elements, z_order, enabled, guid } =
    form.value
  const payload = {
    name: name.trim(),
    description: description || null,
    media_scope,
    target,
    condition: conditionEnabled.value ? condition : null,
    elements,
    z_order: Number(z_order) || 0,
    enabled,
  }
  saving.value = true
  try {
    const saved = guid
      ? await updateOverlayTemplate(guid, payload)
      : await createOverlayTemplate(payload)
    emit('saved', saved)
  } catch {
    $q.notify({ type: 'negative', message: t('adminOverlays.saveFailed') })
  } finally {
    saving.value = false
  }
}
</script>
<style scoped>
.preview-frame {
  border-radius: 12px;
  overflow: hidden;
  background: rgba(255, 255, 255, 0.04);
}
</style>
