<template>
  <section class="admin-card admin-panel" :aria-labelledby="heading">
    <header class="panel-top">
      <q-icon class="admin-glyph" :name="icon" size="20px" />
      <h2 :id="heading">{{ title }}</h2>
      <span v-if="count != null" class="total">{{ count }}</span>
      <router-link v-if="to" class="panel-link" :to="to" :aria-label="title + ' · ' + action">
        <span>{{ action }}</span>
        <q-icon name="mdi-chevron-right" size="20px" />
      </router-link>
      <div v-else-if="$slots.extra" class="extra"><slot name="extra" /></div>
    </header>
    <slot />
  </section>
</template>
<script setup>
import { useId } from 'vue'
const props = defineProps({
  id: String,
  title: { type: String, required: true },
  icon: { type: String, required: true },
  count: Number,
  to: String,
  action: String,
})
const heading = props.id || useId()
</script>
<style scoped lang="scss">
.admin-panel {
  min-width: 0;
  container: panel / inline-size;
  --pad: clamp(14px, 3cqi, 21px);
}
.panel-top {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 65px;
  padding: 11px var(--pad);
  h2 {
    font-size: 16px;
    line-height: 1.25;
    font-weight: 600;
    margin: 0;
    min-width: 0;
    letter-spacing: -0.02em;
    overflow-wrap: anywhere;
  }
}
.total {
  padding: 2px 8px;
  font-size: 12px;
  font-weight: 600;
  color: #d3dae4;
  border-radius: 12px;
  background: #ffffff10;
}
.extra,
.panel-link {
  margin-left: auto;
  font-size: 13px;
  font-weight: 550;
  flex: none;
  white-space: nowrap;
}
.panel-link {
  color: #9dcaff;
  border-radius: 8px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 42px;
  min-width: 42px;
  margin-right: -6px;
  padding-left: 6px;
  gap: 1px;
  text-decoration: none;
  &:hover,
  &:focus-visible {
    background: #ffffff0d;
  }
}
@container panel (max-width: 410px) {
  .panel-top {
    gap: 8px;
  }
  .panel-link {
    padding: 0;
    span {
      display: none;
    }
  }
  .admin-glyph {
    width: 32px;
    height: 32px;
  }
}
@container panel (max-width: 325px) {
  .panel-top h2 {
    font-size: 14px;
  }
}
</style>
