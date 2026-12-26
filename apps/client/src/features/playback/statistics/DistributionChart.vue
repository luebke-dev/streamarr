<template>
  <section class="panel">
    <div class="heading">
      <h2>{{ title }}</h2>
      <slot />
    </div>
    <ul class="distribution">
      <li v-for="(item, index) in items" :key="item.key">
        <component
          :is="item.to ? 'router-link' : 'span'"
          :to="item.to"
          class="row-title"
          :title="item.label"
        >
          <span v-if="ranked" class="position">{{ String(index + 1).padStart(2, '0') }}</span>
          <span class="name">{{ item.label }}</span>
        </component>
        <span class="summary">{{ item.summary }}</span>
        <div class="progress-row">
          <div
            class="meter"
            :role="item.parts?.length ? 'img' : undefined"
            :aria-label="item.parts?.length ? details(item).join(', ') : undefined"
          >
            <LibraryBar
              :parts="item.parts || [{ key: item.library, value: 1 }]"
              :style="{ width: intensity(item.value, max) + '%' }"
            />
          </div>
          <span v-if="item.info" class="detail">{{ item.info }}</span>
        </div>
        <q-tooltip v-if="item.parts?.length">
          <div v-for="line in details(item)" :key="line">{{ line }}</div>
        </q-tooltip>
      </li>
    </ul>
  </section>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { describeParts, intensity } from './report'
import LibraryBar from './LibraryBar.vue'

const props = defineProps({
  items: { type: Array, required: true },
  title: { type: String, required: true },
  ranked: Boolean,
  total: { type: Number, default: 0 },
})
const max = computed(() => props.total || Math.max(1, ...props.items.map((i) => i.value)))
const { t, locale } = useI18n()
const details = (item) => describeParts(item.parts, item.measure, t, locale.value)
</script>

<style scoped>
.distribution {
  margin: 16px 0 0;
  padding: 0;
  display: grid;
  gap: 15px;
  list-style: none;
  font-variant-numeric: tabular-nums;
}
li {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 5px 12px;
  align-items: center;
}
.row-title {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 14px;
  color: #f6f7fa;
  text-decoration: none;
}
a.row-title:hover {
  color: var(--accent);
}
.name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 600;
}
.position {
  color: var(--dim);
  font-size: 11px;
  width: 16px;
}
.summary {
  font-size: 13px;
  font-weight: 550;
  color: #edf0f9;
}
.detail {
  color: var(--dim);
  font-size: 11px;
  text-align: right;
}
.progress-row {
  display: flex;
  align-items: center;
  gap: 12px;
  grid-column: 1/-1;
}
.meter {
  height: 5px;
  border-radius: 12px;
  background: #ffffff0f;
  flex: 1;
  min-width: 20%;
}
.meter .library-bar {
  max-width: 100%;
}
</style>
