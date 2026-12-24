<template>
  <div class="avatar-field">
    <UserAvatar :user="{ ...user, picture: preview }" size="68px" />
    <div class="avatar-controls">
      <strong>{{ t('settings.profilePhoto') }}</strong>
      <span class="avatar-hint">{{ t('settings.profilePhotoHint') }}</span>
      <div class="avatar-actions">
        <input
          ref="picker"
          type="file"
          accept="image/png,image/jpeg,image/webp"
          hidden
          @change="pick"
        />
        <q-btn
          type="button"
          dense
          no-caps
          flat
          color="light-blue-3"
          icon="mdi-image-plus-outline"
          :label="t(preview ? 'settings.replacePhoto' : 'settings.selectPhoto')"
          :disable="disabled"
          :loading="reading"
          @click="picker.click()"
        />
        <q-btn
          v-if="preview"
          type="button"
          flat
          dense
          no-caps
          :label="t('settings.removePhoto')"
          :disable="disabled || reading"
          @click="remove"
        />
      </div>
      <span v-if="failed" class="text-negative" role="alert">{{ t('settings.invalidPhoto') }}</span>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import UserAvatar from 'src/shared/components/UserAvatar.vue'
import { profileThumbnail } from 'src/features/account/profileThumbnail'

const props = defineProps({
  user: { type: Object, required: true },
  modelValue: { type: String, default: undefined },
  disabled: Boolean,
})
const emit = defineEmits(['update:modelValue', 'reading'])
const { t } = useI18n()
const picker = ref(null)
const reading = ref(false)
const failed = ref(false)
const preview = computed(() => {
  if (props.modelValue === undefined) return props.user.picture
  return props.modelValue ? 'data:image/png;base64,' + props.modelValue : ''
})
function remove() {
  failed.value = false
  emit('update:modelValue', props.user.picture ? null : undefined)
}

let active = true
onBeforeUnmount(() => {
  active = false
  if (reading.value) emit('reading', false)
})
async function pick(event) {
  const file = event.target.files?.[0]
  event.target.value = ''
  if (!file || props.disabled || reading.value) return
  const owner = props.user.guid
  reading.value = true
  failed.value = false
  emit('reading', true)
  try {
    const data = await profileThumbnail(file)
    if (active && owner === props.user.guid) emit('update:modelValue', data)
  } catch {
    failed.value = true
  } finally {
    reading.value = false
    if (active) emit('reading', false)
  }
}
</script>

<style scoped>
.avatar-field {
  display: flex;
  align-items: center;
  gap: 18px;
  padding-bottom: 18px;
  border-bottom: 1px solid var(--line);
  margin-bottom: 8px;
}
.avatar-controls {
  min-width: 0;
  display: grid;
  gap: 5px;
}
.avatar-hint {
  color: var(--muted);
  font-size: 13px;
}
.avatar-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 0 10px;
  margin-left: -4px;
}
.avatar-actions :deep(.q-btn) {
  min-height: 40px;
}
@media (max-width: 400px) {
  .avatar-field {
    align-items: flex-start;
    gap: 12px;
  }
}
</style>
