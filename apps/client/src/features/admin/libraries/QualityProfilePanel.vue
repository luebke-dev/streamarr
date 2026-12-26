<template>
  <div class="settings-panel">
    <div class="switch-list">
      <q-toggle
        dense
        left-label
        v-model="form.upgrade_allowed"
        :disable="busy"
        :aria-label="t('qualityProfile.upgradeAllowed')"
      >
        <span class="switch-copy">
          <strong>{{ t('qualityProfile.upgradeAllowed') }}</strong>
          <span>{{ t('qualityProfile.cutoffHint') }}</span>
        </span>
      </q-toggle>
    </div>
    <q-select
      :model-value="selection.target"
      @update:model-value="form.cutoff = $event"
      :disable="busy || !form.upgrade_allowed || !selection.allowed.length"
      :options="selection.allowed"
      option-value="id"
      :option-label="(item) => labelFor(item.id)"
      :label="t('qualityProfile.cutoff')"
      emit-value
      map-options
      dense
      outlined
    />
    <p v-if="variant === 'favorites'" class="form-note">{{ t('qualityProfile.favoritesHint') }}</p>
  </div>
  <div class="admin-card rule-list">
    <q-expansion-item
      icon="mdi-sort-variant"
      :label="t('qualityProfile.rank')"
      :caption="
        t('qualityProfile.enabledCount', {
          count: selection.allowed.length,
          total: form.items?.length || 0,
        })
      "
    >
      <p class="form-note q-px-md q-pb-sm">{{ t('qualityProfile.orderHint') }}</p>
      <ol class="quality-rows">
        <li v-for="(item, idx) in form.items" :key="item.id">
          <q-checkbox
            dense
            v-model="item.allowed"
            :label="labelFor(item.id)"
            :disable="busy"
            :class="{ 'text-grey-6': !item.allowed }"
          />
          <q-btn
            v-for="direction in [-1, 1]"
            :key="direction"
            flat
            dense
            round
            :icon="direction < 0 ? 'mdi-chevron-up' : 'mdi-chevron-down'"
            :aria-label="
              t(direction < 0 ? 'qualityProfile.moveUp' : 'qualityProfile.moveDown', {
                name: labelFor(item.id),
              })
            "
            :disable="busy || !form.items[idx + direction]"
            @click="move(idx, direction)"
          />
        </li>
      </ol>
    </q-expansion-item>
    <q-separator />
    <q-expansion-item
      v-model="formatsOpen"
      icon="mdi-tune"
      :label="t('qualityProfile.formatsAndDelays')"
      :caption="
        t('qualityProfile.delaySummary', { usenet: form.usenet_delay, torrent: form.torrent_delay })
      "
    >
      <div class="q-pa-md">
        <div class="fields three">
          <q-input
            v-for="key in fields"
            :key="key"
            v-model.number="form[key]"
            type="number"
            step="1"
            dense
            outlined
            :disable="busy"
            :clearable="key.endsWith('score')"
            :label="t('qualityProfile.' + key)"
            hide-bottom-space
            lazy-rules
            :rules="[(value) => validField(key, value)]"
            @clear="form[key] = null"
          />
        </div>
        <div v-for="(rule, i) in form.formats" :key="i" class="format-fields">
          <q-input
            v-model="rule.name"
            dense
            outlined
            hide-bottom-space
            lazy-rules
            :disable="busy"
            maxlength="80"
            :label="t('common.name')"
            :rules="[required]"
          />
          <q-input
            v-model="rule.contains"
            dense
            outlined
            hide-bottom-space
            lazy-rules
            :disable="busy"
            maxlength="300"
            :label="t('qualityProfile.contains', { example: 'A|B' })"
            :rules="[required]"
          />
          <div class="format-points">
            <q-input
              v-model.number="rule.points"
              type="number"
              dense
              outlined
              hide-bottom-space
              lazy-rules
              :disable="busy"
              :rules="[(value) => validField('points', value)]"
              :label="t('qualityProfile.points')"
            />
            <q-toggle
              dense
              v-model="rule.required"
              :disable="busy"
              :label="t('qualityProfile.required')"
            />
            <q-btn
              flat
              round
              icon="mdi-delete-outline"
              :disable="busy"
              :aria-label="t('common.delete')"
              @click="form.formats.splice(i, 1)"
            />
          </div>
        </div>
        <q-btn
          flat
          no-caps
          icon="mdi-plus"
          color="primary"
          class="q-mt-sm"
          :disable="busy || form.formats.length >= 100"
          :label="t('qualityProfile.addFormat')"
          @click="form.formats.push({ name: '', contains: '', points: 0, required: false })"
        />
      </div>
    </q-expansion-item>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { qualityTarget } from './qualityProfile'

const { t } = useI18n()
const form = defineModel('profile', { type: Object, required: true })
const props = defineProps({
  qualities: { type: Array, required: true },
  busy: Boolean,
  variant: { type: String, default: 'standard' },
})
const fields = ['minimum_score', 'target_score', 'upgrade_delta', 'usenet_delay', 'torrent_delay']
const formatsOpen = ref(false)
const labels = computed(() => new Map(props.qualities.map(({ id, label }) => [id, label])))
const labelFor = (id) => labels.value.get(id) || id
const selection = computed(() => qualityTarget(form.value))

function move(index, delta) {
  const items = form.value.items
  if (!items[index + delta]) return
  const [item] = items.splice(index, 1)
  items.splice(index + delta, 0, item)
}

function invalid(key) {
  formatsOpen.value = true
  return t('qualityProfile.' + key)
}
function required(value) {
  return !!value?.trim() || invalid('fieldRequired')
}
function validField(key, value) {
  if (key.endsWith('score') && (value == null || value === '')) return true
  if (value === '' || value == null || !Number.isInteger(Number(value)))
    return invalid('wholeNumber')
  if (key === 'upgrade_delta' && value < 1) return invalid('positiveGain')
  if (key.endsWith('delay') && (value < 0 || value > 10080)) return invalid('delayRange')
  if (key === 'points' && Math.abs(value) > 100000) return invalid('pointsRange')
  return true
}
</script>

<style scoped>
.switch-list .q-toggle {
  padding-top: 0;
}
.quality-rows {
  list-style: none;
  padding: 0 16px 10px;
  margin: 0;
}
.quality-rows li {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 40px 40px;
  align-items: center;
  min-height: 48px;
  border-top: 1px solid var(--settings-border);
}
.quality-rows .q-checkbox {
  min-height: 42px;
  flex-wrap: nowrap;
  overflow-wrap: anywhere;
}
.quality-rows .q-btn {
  height: 40px;
}
.format-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr)) minmax(250px, 1fr);
  gap: 12px;
  margin-top: 16px;
  padding-top: 16px;
  border-top: 1px solid var(--settings-border);
}
.format-points {
  display: flex;
  align-items: center;
  gap: 14px;
}
.format-points .q-field {
  flex: 1;
}
@container system-settings (max-width: 760px) {
  .format-fields {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
