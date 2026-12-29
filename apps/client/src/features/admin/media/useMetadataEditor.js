import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { getEditableMetadata, updateManualMetadata } from 'src/features/library/mediaService'

export function useMetadataEditor(item, saved) {
  const { t, locale } = useI18n()
  const language = ref('')
  const metadata = ref(null)
  const values = ref({})
  const locks = ref({})
  const saving = ref(false)
  const loading = ref(false)
  const error = ref(false)
  let revision = 0

  const fields = computed(() => metadata.value?.fields || [])
  const languages = computed(() => {
    const names = new Intl.DisplayNames(locale.value, { type: 'language' })
    const options = (metadata.value?.languages || [])
      .map((value) => ({ value, label: names.of(value) || value }))
      .sort((a, b) => a.label.localeCompare(b.label, locale.value))
    return [{ value: '', label: t('metadataEditor.original') }, ...options]
  })
  const locked = (field) => locks.value[field.key] ?? field.locked
  const current = (field) => (field.key in values.value ? values.value[field.key] : field.value)

  function edit(field, input) {
    const { key, kind, value } = field
    let next = input === '' || input == null ? null : input
    if (kind === 'number' && next != null) next = Number(next)
    if (kind === 'list') next = [...new Set(next || [])]
    if (
      next === value ||
      (kind === 'list' &&
        next.length === value.length &&
        next.every((name, i) => name === value[i]))
    ) {
      delete values.value[key]
      delete locks.value[key]
    } else {
      values.value[key] = next
      locks.value[key] = true
    }
  }

  // Never send a complete detail snapshot. It can contain translations and
  // a stale copy of another admin's edit, or of the game launch settings.
  const changes = computed(() => {
    const patch = {}
    const attributes = {}
    const fieldLocks = {}
    for (const field of fields.value) {
      const { key } = field
      const changed = key in values.value
      if (changed) {
        const target = field.attribute ? attributes : patch
        target[key] = values.value[key]
      }
      if (changed || locked(field) !== field.locked) fieldLocks[key] = locked(field)
    }
    if (language.value) patch.language = language.value
    if (Object.keys(attributes).length) patch.attributes = attributes
    if (Object.keys(fieldLocks).length) patch.field_locks = fieldLocks
    return patch
  })
  const dirty = computed(() => Boolean(changes.value.field_locks))
  const valid = computed(() =>
    fields.value.every((field) => {
      const value = current(field)
      if (field.key === 'title' && !language.value) return Boolean(value?.trim())
      if (field.kind === 'number' && value != null)
        return Number.isSafeInteger(value) && value >= 0 && value <= field.maximum
      return true
    }),
  )

  function clearDraft() {
    values.value = {}
    locks.value = {}
    error.value = false
  }

  async function load(nextLanguage = language.value) {
    const request = ++revision
    language.value = nextLanguage
    clearDraft()
    loading.value = true
    try {
      const data = await getEditableMetadata(item.value.guid, nextLanguage)
      if (revision === request) metadata.value = data
    } catch {
      if (revision === request) {
        metadata.value = null
        error.value = true
      }
    } finally {
      if (revision === request) loading.value = false
    }
  }

  watch(
    item,
    (next, previous) => {
      if (next.guid !== previous?.guid) {
        saving.value = false
        void load('')
      } else if (!dirty.value && !saving.value) {
        // A provider, a new translation or the adjacent artwork tab changed this item.
        void load()
      }
    },
    { immediate: true },
  )

  async function save() {
    if (saving.value || loading.value || !dirty.value || !valid.value) return
    const id = item.value.guid
    const request = revision
    saving.value = true
    error.value = false
    try {
      await updateManualMetadata(id, changes.value)
      if (request !== revision) return
      clearDraft()
      saved()
      await load()
    } catch {
      if (request === revision) error.value = true
    } finally {
      if (id === item.value.guid) saving.value = false
    }
  }

  return {
    language,
    languages,
    fields,
    current,
    locked,
    edit,
    locks,
    valid,
    dirty,
    saving,
    loading,
    error,
    load,
    save,
  }
}
