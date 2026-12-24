<template>
  <q-dialog ref="dialogRef" @hide="onDialogHide">
    <q-card dark class="list-dialog">
      <q-card-section>
        <div class="text-h6">{{ t('listPage.editListTitle') }}</div>
      </q-card-section>

      <q-card-section class="q-pt-none q-gutter-md">
        <q-input
          v-model="form.name"
          :label="t('listPage.listName')"
          outlined
          dense
          hide-bottom-space
          :rules="[(val) => !!val?.trim() || t('listPage.listNameRequired')]"
        />

        <q-input
          v-model="form.description"
          :label="t('listPage.listDescription')"
          outlined
          dense
          type="textarea"
          autogrow
        />

        <!-- Translations -->
        <q-expansion-item
          :label="t('listPage.translations')"
          icon="mdi-translate"
          dense
          header-class="text-grey-4"
        >
          <div class="q-gutter-md q-pa-sm">
            <div v-for="loc in AVAILABLE_LOCALES" :key="loc" class="q-gutter-sm">
              <div class="text-caption text-grey-5">{{ loc }}</div>
              <q-input
                v-model="form.name_translations[loc]"
                :label="t('listPage.listName') + ` (${loc})`"
                outlined
                dense
              />
              <q-input
                v-model="form.description_translations[loc]"
                :label="t('listPage.listDescription') + ` (${loc})`"
                outlined
                dense
                type="textarea"
                autogrow
              />
            </div>
          </div>
        </q-expansion-item>

        <q-select
          v-model="form.visibility"
          :label="t('listPage.listVisibility')"
          :options="visibilityOptions"
          outlined
          dense
          emit-value
          map-options
        />

        <q-input
          v-model="form.tags"
          :label="t('listPage.listTags')"
          :hint="t('listPage.listTagsHint')"
          outlined
          dense
        />
      </q-card-section>

      <q-card-actions align="right">
        <q-btn flat no-caps :label="t('common.cancel')" color="grey-4" @click="onDialogCancel" />
        <q-btn
          unelevated
          rounded
          no-caps
          :label="t('listPage.save')"
          color="primary"
          :loading="saving"
          :disable="!form.name.trim()"
          @click="saveList"
        />
      </q-card-actions>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { ref, computed } from 'vue'
import { useDialogPluginComponent, useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { AVAILABLE_LOCALES } from 'src/i18n'
import { useListsStore } from 'src/features/library/lists/lists'
import { logger } from 'src/shared/utils/logger'

const { t } = useI18n()
const $q = useQuasar()
const listsStore = useListsStore()

const props = defineProps({
  list: { type: Object, required: true },
  playlist: Boolean,
})

defineEmits([...useDialogPluginComponent.emits])

const { dialogRef, onDialogHide, onDialogCancel, onDialogOK } = useDialogPluginComponent()

const saving = ref(false)

function buildTranslations(existing) {
  return { ...Object.fromEntries(AVAILABLE_LOCALES.map((loc) => [loc, ''])), ...existing }
}

const form = ref({
  name: props.list.name || '',
  description: props.list.description || '',
  visibility: props.list.visibility || 'PRIVATE',
  tags: props.list.tags || '',
  name_translations: buildTranslations(props.list.name_translations),
  description_translations: buildTranslations(props.list.description_translations),
})

const visibilityOptions = computed(() => [
  { label: t('listPage.public'), value: 'PUBLIC' },
  { label: t('listPage.private'), value: 'PRIVATE' },
  { label: t('listPage.unlisted'), value: 'UNLISTED' },
])

function cleanTranslations(obj) {
  const result = {}
  for (const [k, v] of Object.entries(obj)) {
    if (v && v.trim()) result[k] = v.trim()
  }
  return Object.keys(result).length > 0 ? result : null
}

async function saveList() {
  if (!form.value.name.trim() || saving.value) return

  saving.value = true
  try {
    const updated = await listsStore.updateList(
      props.list.guid,
      {
        name: form.value.name.trim(),
        description: form.value.description || null,
        visibility: form.value.visibility,
        tags: form.value.tags || null,
        name_translations: cleanTranslations(form.value.name_translations),
        description_translations: cleanTranslations(form.value.description_translations),
      },
      { playlist: props.playlist },
    )
    onDialogOK(updated)
  } catch (err) {
    logger.error('Error updating list:', err)
    $q.notify({ type: 'negative', message: t('listPage.failedToUpdateList') })
  } finally {
    saving.value = false
  }
}
</script>
