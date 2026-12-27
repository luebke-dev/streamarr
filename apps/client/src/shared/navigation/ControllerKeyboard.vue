<template>
  <q-dialog :model-value="true" @update:model-value="emit('close')">
    <q-card class="controller-keyboard" data-tv-keyboard>
      <div class="row items-center q-mb-sm">
        <h2 class="col text-h6 ellipsis q-ma-none">{{ title }}</h2>
        <q-btn flat round icon="mdi-close" :aria-label="t('couch.back')" @click="emit('close')" />
      </div>
      <textarea
        v-if="multiline"
        ref="editor"
        v-model="draft"
        :maxlength="limit"
        :aria-label="title"
        rows="3"
        inputmode="none"
      />
      <input
        v-else
        ref="editor"
        v-model="draft"
        :type="secret ? 'password' : 'text'"
        :maxlength="limit"
        :aria-label="title"
        autocomplete="off"
        spellcheck="false"
        inputmode="none"
        @keydown.enter.prevent="apply"
      />
      <div class="tv-keys">
        <q-btn
          v-for="(letter, index) in letters"
          :key="index"
          :data-couch-item="'keyboard-' + index"
          flat
          no-caps
          :data-tv-default="index === 0 ? '' : undefined"
          :label="letter"
          @click="insert(letter)"
        />
        <q-btn
          flat
          :color="upper ? 'primary' : undefined"
          icon="mdi-apple-keyboard-shift"
          data-tv-action="search"
          :aria-pressed="upper"
          :aria-label="t('couch.case')"
          @click="upper = !upper"
        />
        <q-btn flat :label="special ? 'ABC' : '@#?'" @click="special = !special" />
        <q-btn
          v-if="multiline"
          flat
          icon="mdi-keyboard-return"
          :aria-label="t('couch.newline')"
          @click="insert('\n')"
        />
        <q-btn
          flat
          no-caps
          :class="multiline ? 'span-2' : 'span-3'"
          :label="t('couch.space')"
          @click="insert(' ')"
        />
        <q-btn
          flat
          icon="mdi-backspace-outline"
          data-tv-action="play"
          :aria-label="t('couch.erase')"
          @click="erase"
        />
        <q-btn
          unelevated
          no-caps
          class="span-3"
          color="primary"
          data-tv-action="menu"
          :disable="!valid"
          :label="t(field ? 'common.apply' : 'moviesPage.search')"
          @click="apply"
        />
      </div>
    </q-card>
  </q-dialog>
</template>
<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { selectFilter, textField } from './tvNavigation'

const props = defineProps({ request: { type: Object, required: true } })
const emit = defineEmits(['close'])
const { t } = useI18n()
const { field, query, submit } = props.request
const editor = ref(null)
const multiline = field?.tagName === 'TEXTAREA'
const secret = field?.type === 'password'
const numeric = field?.type === 'number'
const limit = !field ? 100 : field.maxLength >= 0 ? field.maxLength : undefined
const title = !field
  ? t('moviesPage.search')
  : field.getAttribute('aria-label') ||
    field.closest('.q-field')?.querySelector('.q-field__label')?.textContent ||
    field.placeholder ||
    t('couch.keyboard')

// Keep the draft in this dialog only. B discards it without touching the field.
const draft = ref(field?.value ?? query ?? '')
const upper = ref(false)
const special = ref(false)
const symbols = 'äöüß!"#$%&\'()*+,-./:;<=>?@[\\]^_' + String.fromCharCode(96) + '{|}~'
const letters = computed(() => {
  const keys = special.value ? symbols : 'abcdefghijklmnopqrstuvwxyz1234567890'
  return upper.value ? keys.replace('ß', 'ẞ').toUpperCase() : keys
})
const valid = computed(() => {
  if (!field) return draft.value.trim().length >= 2
  if (!numeric || !draft.value) return true
  return (
    /^-?(?:\d+(?:\.\d+)?|\.\d+)(?:e[+-]?\d+)?$/i.test(draft.value) &&
    Number.isFinite(Number(draft.value))
  )
})

onMounted(() => {
  const end = draft.value.length
  editor.value?.setSelectionRange(end, end)
})

function insert(text, erasePrevious = false) {
  const input = editor.value
  let start = input.selectionStart
  const end = input.selectionEnd
  if (erasePrevious && start === end && start) {
    start -= Array.from(input.value.slice(0, start)).pop().length
  }
  if (limit != null && input.value.length + text.length - (end - start) > limit) return
  input.setRangeText(text, start, end, 'end')
  draft.value = input.value
  const caret = start + text.length
  input.setSelectionRange(caret, caret)
  if (input.selectionEnd === input.value.length) {
    input.scrollLeft = input.scrollWidth
    input.scrollTop = input.scrollHeight
  }
}

function erase() {
  insert('', true)
}

async function apply() {
  if (!valid.value) return
  emit('close')
  if (!field) return submit(draft.value)
  // QSelect needs focus after the keyboard dialog releases its focus trap.
  await nextTick()
  if (!field.isConnected || field.value === draft.value) return
  if (selectFilter(field)) field.focus({ preventScroll: true })
  else if (!textField(field)) return
  field.value = draft.value
  field.dispatchEvent(new Event('input', { bubbles: true }))
  field.dispatchEvent(new Event('change', { bubbles: true }))
}
</script>
<style scoped lang="scss">
.controller-keyboard {
  width: min(94vw, 46rem);
  max-width: 94vw;
  padding: clamp(12px, 2.5vh, 28px);
  background: #191919;
  color: white;
  border-radius: 12px;
  input,
  textarea {
    width: 100%;
    font-size: 1.25rem;
    background: #101010;
    color: white;
    border: 1px solid #555;
    border-radius: 10px;
    padding: 10px 12px;
    margin-bottom: 12px;
  }
}
.tv-keys {
  display: grid;
  grid-template-columns: repeat(9, minmax(0, 1fr));
  gap: clamp(4px, 0.6vw, 10px);
  .q-btn {
    padding: 0;
    min-height: clamp(34px, 6vh, 60px);
    border-radius: 9px;
    font-size: clamp(0.82rem, 1.35vw, 1.25rem);
  }
  .q-btn--flat {
    background: #303030;
  }
  .span-2 {
    grid-column: span 2;
  }
  .span-3 {
    grid-column: span 3;
  }
}
</style>
