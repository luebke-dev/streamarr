<template>
  <div class="game-keyboard" @contextmenu.prevent>
    <div v-for="(row, i) in rows" :key="i">
      <button v-for="(code, j) in row" :key="code" type="button" @click="tap(code)">
        {{ labels[i][j] }}
      </button>
    </div>
    <div>
      <button :disabled="!!fixedLayout" @click="switchLayout">
        {{ german ? 'DE' : 'US' }}
      </button>
      <button :aria-pressed="shift" @click="shift = !shift">⇧</button>
      <button @click="tap('Escape')">Esc</button>
      <button @click="tap('Tab')">Tab</button>
      <button @click="tap('KeyQ', true)">@</button>
      <button class="space" @click="tap('Space')">␣</button>
      <button @click="tap('Backspace')">⌫</button>
      <button @click="tap('Enter')">↵</button>
      <button @click="$emit('close')">✕</button>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useAuthStore } from 'src/shared/session/auth'
const props = defineProps({
  fixedLayout: { type: String, default: '', validator: (v) => ['', 'de', 'us'].includes(v) },
})
const emit = defineEmits(['key', 'close'])
const shift = ref(false)
const german = ref(props.fixedLayout === 'de')
let manual = false
function switchLayout() {
  manual = true
  german.value = !german.value
}
if (!props.fixedLayout) {
  useAuthStore()
    .fetchGamingPreferences()
    .then((prefs) => {
      if (!manual) german.value = prefs.keyboard_layout === 'de'
    })
    .catch(() => {})
}
const letters = (row) => Array.from(row, (c) => 'Key' + c)
const rows = [
  [...Array.from('1234567890', (c) => 'Digit' + c), 'Minus', 'Equal'],
  [...letters('QWERTYUIOP'), 'BracketLeft', 'BracketRight'],
  [...letters('ASDFGHJKL'), 'Semicolon', 'Quote', 'Backslash'],
  [...letters('ZXCVBNM'), 'Comma', 'Period', 'Slash', 'Backquote'],
]
const labels = computed(() => {
  if (german.value)
    return shift.value
      ? ['!"§$%&/()=?`', 'QWERTZUIOPÜ*', "ASDFGHJKLÖÄ'", 'YXCVBNM;:_°']
      : ['1234567890ß´', 'qwertzuiopü+', 'asdfghjklöä#', 'yxcvbnm,.-^']
  return shift.value
    ? ['!@#$%^&*()_+', 'QWERTYUIOP{}', 'ASDFGHJKL:"|', 'ZXCVBNM<>?~']
    : ['1234567890-=', 'qwertyuiop[]', "asdfghjkl;'\\", 'zxcvbnm,./`']
})
// Send physical keys only. Never accumulate the typed value.
function tap(code, at = false) {
  const modifier = at ? (german.value ? 'AltRight' : 'ShiftLeft') : shift.value ? 'ShiftLeft' : null
  if (at && !german.value) code = 'Digit2'
  if (modifier) emit('key', modifier, true)
  emit('key', code, true)
  emit('key', code, false)
  if (modifier) emit('key', modifier, false)
  shift.value = false
}
</script>

<style scoped lang="scss">
.game-keyboard {
  position: absolute;
  bottom: env(safe-area-inset-bottom);
  left: 50%;
  transform: translateX(-50%);
  z-index: 6;
  width: min(94%, 760px);
  padding: 5px;
  border-radius: 12px;
  background: var(--game-panel, #071321ee);
  touch-action: manipulation;
  div {
    display: flex;
    gap: 4px;
    margin: 2px;
  }
  button {
    flex: 1;
    min-width: 0;
    padding: 0;
    border: 0;
    border-radius: 7px;
    background: #253546;
    color: white;
    font: 500 17px system-ui;
    height: clamp(26px, 6.8dvh, 44px);
  }
  button:active,
  button[aria-pressed='true'] {
    background: #1976d2;
  }
  .space {
    flex: 3;
  }
}
</style>
