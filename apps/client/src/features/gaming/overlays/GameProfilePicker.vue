<template>
  <div class="game-profiles" @keydown.stop @keyup.stop>
    <div v-if="!mode" class="picker-row">
      <select
        :value="game.index"
        :aria-label="t('playPage.layoutProfile')"
        @change="layouts.choose(Number($event.target.value))"
      >
        <option v-for="(profile, i) in game.list" :key="i" :value="i">
          {{ profile.name || t('playPage.profileBase') }}
        </option>
      </select>
      <button
        v-for="action in actions"
        :key="action.key"
        type="button"
        :aria-label="t('playPage.' + action.key)"
        :title="t('playPage.' + action.key)"
        @click="edit(action.key)"
      >
        <i :class="'mdi mdi-' + action.icon" />
      </button>
    </div>
    <form v-else @submit.prevent="submit">
      <div v-if="deleting">{{ t('playPage.profileConfirm', { name: current.name }) }}</div>
      <template v-else>
        <input
          ref="field"
          v-model="name"
          maxlength="40"
          required
          :placeholder="t('playPage.profileName')"
          :aria-label="t('playPage.profileName')"
          @keydown.esc.prevent="mode = ''"
        />
        <small v-if="name.trim() && !valid && name.trim() !== current.name">{{
          t('playPage.profileDuplicate')
        }}</small>
      </template>
      <div class="row justify-end">
        <button type="button" @click="mode = ''">{{ t('playPage.profileCancel') }}</button>
        <button type="submit" :disabled="!deleting && !valid" :class="{ danger: deleting }">
          {{ t('playPage.' + mode) }}
        </button>
      </div>
    </form>
  </div>
</template>
<script setup>
import { computed, ref, nextTick, watch } from 'vue'
import { useI18n } from 'vue-i18n'
const { t } = useI18n()
const props = defineProps({ layouts: { type: Object, required: true } })
const game = props.layouts.game
const current = computed(() => game.value.list[game.value.index])
const actions = computed(() => [
  { key: 'profileCopy', icon: 'content-copy' },
  { key: 'profileRename', icon: 'pencil-outline' },
  ...(game.value.index ? [{ key: 'profileDelete', icon: 'trash-can-outline' }] : []),
])
const mode = ref('')
const name = ref('')
const field = ref(null)
const deleting = computed(() => mode.value === 'profileDelete')
const valid = computed(
  () =>
    props.layouts.validName(name.value) &&
    name.value.trim().toLowerCase() !== t('playPage.profileBase').toLowerCase(),
)
watch(current, () => {
  mode.value = ''
})
async function edit(key) {
  name.value = key === 'profileRename' ? current.value.name : ''
  mode.value = key
  await nextTick()
  field.value?.focus()
  field.value?.select()
}
function submit() {
  if (deleting.value) props.layouts.remove()
  else if (!valid.value) return
  else if (mode.value === 'profileCopy') props.layouts.copy(name.value)
  else if (mode.value === 'profileRename') props.layouts.rename(name.value)
  mode.value = ''
}
</script>
<style scoped>
.picker-row {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 8px;
}
form,
input {
  width: 100%;
  min-width: 0;
}
select,
input,
button {
  background: #ffffff12;
  color: white;
  border: 0;
  border-radius: 10px;
  padding: 8px;
  min-height: 42px;
}
select {
  flex: 1;
  min-width: 0;
}
option {
  background: #101820;
}
button {
  min-width: 42px;
  cursor: pointer;
}
button[type='submit'] {
  background: #1468bf;
}
button.danger {
  background: #a63140;
}
button:disabled {
  opacity: 0.5;
}
i {
  font-size: 19px;
}
.row {
  margin-top: 6px;
  gap: 6px;
}
small {
  color: #ffd184;
}
</style>
