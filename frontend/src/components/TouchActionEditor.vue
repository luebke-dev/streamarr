<template>
  <div class="action-shade" data-layout-tool @click.self="emit('close')">
    <form class="action-editor" @submit.prevent="save">
      <header>
        <strong>{{ t('playPage.' + (radial ? 'addWheel' : 'addAction')) }}</strong>
        <q-btn
          v-if="item"
          type="button"
          flat
          round
          dense
          icon="mdi-delete-outline"
          color="negative"
          :aria-label="t('playPage.deleteAction')"
          @click="emit('remove')"
        />
        <q-btn
          type="button"
          round
          dense
          flat
          icon="mdi-close"
          :aria-label="t('playPage.cancel')"
          @click="emit('close')"
        />
        <q-btn
          type="submit"
          round
          dense
          flat
          icon="mdi-check"
          color="positive"
          :aria-label="t('playPage.layoutSave')"
        />
      </header>
      <section>
        <input
          v-model.trim="name"
          maxlength="16"
          :aria-label="t('playPage.actionName')"
          :placeholder="t('playPage.actionName')"
        />
        <details class="icon-field">
          <summary>
            <i v-if="icon" class="mdi" :class="'mdi-' + icon" /> {{ t('playPage.actionIcon') }}
          </summary>
          <div class="icon-list">
            <button
              type="button"
              :aria-pressed="!icon"
              :aria-label="t('playPage.noActionIcon')"
              @click="icon = ''"
            >
              <i class="mdi mdi-cancel" />
            </button>
            <button
              v-for="symbol in actionIcons"
              :key="symbol"
              type="button"
              :aria-label="symbol"
              :aria-pressed="icon === symbol"
              @click="icon = symbol"
            >
              <i class="mdi" :class="'mdi-' + symbol" />
            </button>
          </div>
        </details>
        <p>{{ t('playPage.' + (radial ? 'wheelHint' : script ? 'scriptHint' : 'actionHint')) }}</p>
        <label v-if="script" class="script-gap">
          {{ t('playPage.scriptGap') }}
          <input
            type="number"
            required
            min="0.03"
            max="60"
            step="0.01"
            v-model.number="gapSeconds"
          />
        </label>
        <div v-for="(entry, i) in items" :key="i" class="binding">
          <span v-if="radial || script">{{ i + 1 }}</span>
          <input
            v-if="radial"
            v-model.trim="entry.name"
            maxlength="14"
            :aria-label="t('playPage.actionName')"
            :placeholder="keyLabel(entry.code)"
          />
          <select
            :value="isPad(entry.code) ? 'pad' : 'keyboard'"
            :aria-label="t('playPage.actionInput')"
            @change="changeInput(entry, i, $event.target.value)"
          >
            <option value="keyboard">{{ t('playPage.actionKeyboard') }}</option>
            <option value="pad">{{ t('playPage.gameController') }}</option>
          </select>
          <select
            v-model="entry.code"
            @change="entry.mods = entry.mods.filter((m) => m !== entry.code)"
            :aria-label="t('playPage.actionKey')"
          >
            <option
              v-for="code in isPad(entry.code) ? padCodes : actionCodes"
              :key="code"
              :value="code"
            >
              {{ keyLabel(code) }}
            </option>
          </select>
          <div v-if="isPad(entry.code)" class="combo">
            <select :aria-label="t('playPage.addPadKey')" @change="appendPad(entry, $event.target)">
              <option value="">+ {{ t('playPage.actionKey') }}</option>
              <option
                v-for="code in padCodes.filter((c) => !chord(entry).includes(c))"
                :key="code"
                :value="code"
              >
                {{ keyLabel(code) }}
              </option>
            </select>
            <template v-for="(code, j) in chord(entry)" :key="code">
              <span v-if="j">+</span>
              <button
                type="button"
                :disabled="chord(entry).length === 1"
                @click="removePad(entry, code)"
                :aria-label="t('playPage.removePadKey', { key: keyLabel(code) })"
              >
                {{ keyLabel(code) }}{{ chord(entry).length > 1 ? ' ×' : '' }}
              </button>
            </template>
          </div>
          <div v-else class="mods">
            <button
              type="button"
              v-for="mod in modifiers"
              :key="mod"
              :aria-pressed="entry.mods.includes(mod)"
              @click="toggle(entry, mod)"
            >
              {{ keyLabel(mod) }}
            </button>
          </div>
          <div class="repeat-row">
            <label v-if="entry.aura">
              <input
                type="checkbox"
                :checked="!entry.auraDisabled"
                @change="entry.auraDisabled = !$event.target.checked"
              />
              {{ t('playPage.aura.watch') }}
            </label>
            <label v-else-if="!script">
              <input
                type="checkbox"
                :checked="entry.repeatSeconds != null"
                @change="toggleRepeat(entry, $event.target.checked)"
              />
              {{ t('playPage.repeatAction') }}
            </label>
            <label v-if="entry.repeatSeconds != null">
              {{ t('playPage.repeatEvery') }}
              <template v-if="entry.repeatMinSeconds != null">
                <input
                  type="number"
                  inputmode="decimal"
                  required
                  :min="minRepeat"
                  :max="entry.repeatSeconds"
                  step="0.01"
                  v-model.number="entry.repeatMinSeconds"
                  :aria-label="t('playPage.repeatMin')"
                />
                –
              </template>
              <input
                type="number"
                inputmode="decimal"
                required
                :min="minRepeat"
                :max="maxRepeat"
                step="0.01"
                v-model.number="entry.repeatSeconds"
                :aria-label="t('playPage.repeatSeconds')"
              />
              {{ t('playPage.repeatSeconds') }}
            </label>
            <label v-if="entry.repeatSeconds != null">
              <input
                type="checkbox"
                :checked="entry.repeatMinSeconds != null"
                @change="toggleRange(entry, $event.target.checked)"
              />
              {{ t('playPage.repeatRandom') }}
            </label>
            <label v-if="entry.repeatSeconds != null || (entry.aura && !entry.auraDisabled)">
              {{ t('playPage.actionPriority') }}
              <select
                :value="entry.priority ?? 0"
                @change="entry.priority = Number($event.target.value)"
              >
                <option
                  v-for="(key, index) in ['priorityLow', 'priorityNormal', 'priorityHigh']"
                  :key="key"
                  :value="index - 1"
                >
                  {{ t('playPage.' + key) }}
                </option>
              </select>
            </label>
            <small v-if="!script && entry.repeatSeconds != null">{{
              t('playPage.repeatHint')
            }}</small>
          </div>
          <q-btn
            v-if="radial || script"
            type="button"
            dense
            flat
            round
            icon="mdi-minus-circle-outline"
            :disable="radial && items.length <= 2"
            :aria-label="t('playPage.deleteAction')"
            @click="items.splice(i, 1)"
          />
        </div>
        <q-btn
          v-if="items.length < 12"
          type="button"
          flat
          no-caps
          icon="mdi-plus"
          :label="t(radial ? 'playPage.addAction' : 'playPage.addRepeat')"
          @click="addEntry"
        />
      </section>
    </form>
  </div>
</template>
<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  actionIcons,
  actionCodes,
  keyLabel,
  modifiers,
  chord,
  padCodes,
  isPad,
  minRepeat,
  maxRepeat,
  repeatDelay,
} from 'src/utils/touchActions'
const { t } = useI18n()
const props = defineProps({ item: Object, radial: Boolean })
const emit = defineEmits(['save', 'close', 'remove'])
const icon = ref(actionIcons.includes(props.item?.icon) ? props.item.icon : '')
const name = ref(props.item?.name ?? (props.radial ? t('playPage.wheelName') : ''))
function binding(i) {
  return { code: actionCodes[i], mods: [], name: '' }
}
const items = ref(
  props.item?.items.map((e) => ({ ...e, mods: [...(e.mods || [])] })) ??
    Array.from({ length: props.radial ? 4 : 1 }, (_, i) => binding(i)),
)
const gapSeconds = ref(props.item?.gapSeconds ?? (props.item?.script ? 0.03 : 1))
const script = computed(() => !props.radial && items.value.length > 1)
function addEntry() {
  const next = binding(items.value.length)
  if (!props.radial) {
    const first = items.value[0]
    first.repeatSeconds ??= 10
    next.repeatSeconds = 10
    if (isPad(first.code)) next.code = padCodes[0]
  }
  items.value.push(next)
}
function changeInput(entry, i, type) {
  entry.code = type === 'pad' ? padCodes[0] : actionCodes[i]
  entry.mods = []
}
function appendPad(entry, select) {
  if (!isPad(select.value)) return
  entry.mods = [...entry.mods, entry.code]
  entry.code = select.value
  select.value = ''
}
function removePad(entry, code) {
  if (entry.code === code) entry.code = entry.mods.pop()
  else entry.mods = entry.mods.filter((m) => m !== code)
}
function toggle(entry, mod) {
  entry.mods = entry.mods.includes(mod) ? entry.mods.filter((m) => m !== mod) : [...entry.mods, mod]
}
function toggleRepeat(entry, enabled) {
  if (enabled) entry.repeatSeconds = 2
  else {
    delete entry.repeatSeconds
    delete entry.repeatMinSeconds
  }
}
function toggleRange(entry, enabled) {
  if (enabled) entry.repeatMinSeconds = Math.max(minRepeat, entry.repeatSeconds - 1)
  else delete entry.repeatMinSeconds
}
function save() {
  if (
    script.value &&
    (!Number.isFinite(gapSeconds.value) || gapSeconds.value < 0.03 || gapSeconds.value > 60)
  )
    return
  if (items.value.some((entry) => entry.repeatSeconds != null && !repeatDelay(entry))) return
  if (
    items.value.some(
      (e) =>
        e.repeatMinSeconds != null &&
        (!repeatDelay({ repeatSeconds: e.repeatMinSeconds }) ||
          e.repeatMinSeconds > e.repeatSeconds),
    )
  )
    return
  emit('save', {
    name: name.value,
    script: script.value,
    ...(script.value ? { gapSeconds: gapSeconds.value } : {}),
    icon: icon.value,
    items: items.value.map((entry) => ({
      ...entry,
      mods: chord(entry).filter((code) => code !== entry.code),
    })),
  })
}
</script>
<style scoped>
.icon-field {
  margin-top: 8px;
}
.icon-field summary {
  cursor: pointer;
  padding: 7px;
  background: #1a293b;
  border-radius: 8px;
}
.icon-field i {
  font-size: 21px;
}
.icon-list {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(42px, 1fr));
  gap: 4px;
  padding-top: 6px;
}
.action-shade {
  position: absolute;
  inset: 0;
  z-index: 60;
  background: #0009;
  display: grid;
  place-items: center;
  touch-action: pan-y;
}
.action-editor {
  color: white;
  background: #0d1724;
  border: 1px solid #ffffff38;
  border-radius: 18px;
  width: min(94vw, 550px);
  max-height: 92dvh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  font-size: 14px;
}
.script-gap input {
  width: 6em;
}
.script-gap,
header,
.binding,
.mods {
  display: flex;
  align-items: center;
  gap: 6px;
}
header {
  background: #152538;
  padding: 8px 14px;
}
strong {
  flex: 1;
}
section {
  padding: 12px;
  overflow: auto;
  overscroll-behavior: contain;
}
p {
  margin: 8px 0;
  color: #b5c5d8;
}
.repeat-row,
.repeat-row label {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}
.repeat-row {
  flex: 1 1 80%;
}
.repeat-row input[type='checkbox'] {
  flex: none;
  width: 18px;
  height: 18px;
  min-width: 0;
  min-height: 0;
  accent-color: #66cdff;
}
.repeat-row input[type='number'] {
  flex: none;
  width: 85px;
}
.repeat-row small {
  width: 100%;
  color: #bfd1e5;
}
.combo {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
  width: 100%;
}
.combo button {
  background: #16456d;
}
.binding {
  flex-wrap: wrap;
  border-top: 1px solid #ffffff22;
  padding: 8px 0;
}
input,
select,
button {
  background: #20324a;
  border: 1px solid #ffffff22;
  border-radius: 9px;
  color: white;
  padding: 7px;
  min-height: 36px;
}
input {
  width: 100%;
  min-width: 0;
}
.binding input {
  flex: 1;
  min-width: 74px;
}
select {
  max-width: 132px;
}
button[aria-pressed='true'] {
  background: #1264ac;
  border-color: #76ccff;
}
</style>
