<template>
  <q-page class="settings-page">
    <header>
      <q-tabs
        v-model="active"
        class="settings-tabs"
        inline-label
        no-caps
        align="left"
        active-color="white"
        indicator-color="primary"
        narrow-indicator
        :aria-label="label"
      >
        <q-tab
          v-for="item in sections"
          :key="item.value"
          :name="item.value"
          :icon="item.icon"
          :label="item.label"
        >
          <q-icon
            v-if="item.dirty"
            class="section-dirty"
            name="mdi-circle"
            size="8px"
            color="warning"
            :aria-label="t('common.unsavedChanges')"
          />
        </q-tab>
      </q-tabs>
      <q-select
        v-model="active"
        dark
        outlined
        dense
        class="section-select"
        :options="sections"
        map-options
        emit-value
        behavior="menu"
        :aria-label="label"
      >
        <template #prepend><q-icon :name="current.icon" size="21px" /></template>
        <template #append v-if="sections.some((item) => item.dirty)">
          <q-icon
            name="mdi-circle"
            size="8px"
            color="warning"
            :aria-label="t('common.unsavedChanges')"
          />
        </template>
        <template #option="{ itemProps, opt }">
          <q-item v-bind="itemProps">
            <q-item-section avatar><q-icon :name="opt.icon" size="21px" /></q-item-section>
            <q-item-section>{{ opt.label }}</q-item-section>
            <q-item-section v-if="opt.dirty" side>
              <q-icon
                name="mdi-circle"
                size="8px"
                color="warning"
                :aria-label="t('common.unsavedChanges')"
              />
            </q-item-section>
          </q-item>
        </template>
      </q-select>
    </header>
    <slot :current="current" :active="active" :opened="opened" />
  </q-page>
</template>

<script setup>
import { computed, reactive, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'

const props = defineProps({
  sections: { type: Array, required: true },
  label: { type: String, required: true },
})
const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const current = computed(
  () => props.sections.find((s) => s.value === route.query.section) ?? props.sections[0],
)
const active = computed({
  get: () => current.value.value,
  set: (section) =>
    router.replace({
      path: route.path,
      query: { ...route.query, section: section === props.sections[0].value ? undefined : section },
    }),
})
// Keep unsaved fields when switching tabs, and defer private requests until first use.
const opened = reactive(new Set())
watch(active, (key) => opened.add(key), { immediate: true })
</script>

<style lang="scss">
.settings-page {
  width: min(1120px, 100%);
  margin-inline: auto;
  padding: clamp(16px, 3vw, 36px);
  color: #f7f8fb;
  container: system-settings / inline-size;
  --settings-border: #ffffff19;
  --settings-muted: #a7acb6;
  h1,
  h2,
  h3 {
    margin: 0;
    font-weight: 600;
    line-height: 1.24;
    letter-spacing: -0.02em;
  }
  h1 {
    font-size: clamp(23px, 3vw, 32px);
    margin-bottom: 22px;
  }
  h2 {
    font-size: 21px;
  }
  h3 {
    font-size: 16px;
    margin-bottom: 14px;
  }
  .section-select {
    display: none;
  }
  .settings-tabs {
    border-bottom: 1px solid var(--settings-border);
    color: #bbc0cc;
    .q-tab {
      padding-inline: 14px;
      min-height: 48px;
    }
    .section-dirty {
      margin-left: 6px;
    }
    .q-tab__icon {
      font-size: 19px;
    }
    .q-tab__label {
      font-weight: 500;
      letter-spacing: normal;
    }
  }
  .settings-panel {
    margin-top: 24px;
    background: #101115;
    border: 1px solid var(--settings-border);
    border-radius: 16px;
    padding: clamp(16px, 3vw, 28px);
    min-width: 0;
  }
  .section-title {
    margin-bottom: 24px;
  }
  .section-title p,
  .form-note {
    font-weight: 400;
    font-size: 14px;
    color: var(--settings-muted);
    line-height: 1.55;
    margin: 6px 0 0;
  }
  .settings-form,
  .fields,
  .backup-layout {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 22px;
    align-items: start;
  }
  .fields {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 18px;
  }
  .fields.three {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .fields .full {
    grid-column: 1 / -1;
  }
  .q-field {
    min-width: 0;
  }
  .q-field__bottom {
    font-size: 12px;
    line-height: 1.45;
    padding: 5px 0 0;
    min-height: 0;
  }
  .q-field:not(.q-field--error) .q-field__bottom {
    color: var(--settings-muted);
  }
  .q-field--outlined .q-field__control {
    border-radius: 9px;
    background: #08090b;
    &::before {
      border-color: #ffffff30;
    }
  }
  .q-field--outlined.q-field--focused .q-field__control::before {
    border-color: currentColor;
  }
  .q-field__label {
    color: #c0c5d0;
  }
  .q-field--dense .q-field__control,
  .q-field--dense .q-field__marginal {
    min-height: 48px;
    height: auto;
  }
  .q-field--dense.q-field--labeled:not(.q-field--auto-height) .q-field__native {
    min-height: 48px;
    padding-top: 19px;
  }
  .q-field--dense.q-field--labeled.q-field--auto-height .q-field__control-container {
    padding-top: 17px;
    .q-field__native {
      min-height: 31px;
      padding-top: 0;
    }
  }
  .q-field--dense .q-field__label {
    top: 14px;
  }
  .q-field--dense.q-field--float .q-field__label {
    transform: translateY(-46%) scale(0.75);
  }
  .form-actions {
    display: flex;
    justify-content: flex-end;
    gap: 12px;
    flex-wrap: wrap;
  }
  .form-actions .q-btn,
  .backup-layout .q-btn {
    min-height: 42px;
    border-radius: 10px;
    font-weight: 600;
    letter-spacing: 0;
  }
  .feature-section {
    margin-top: 24px;
    padding-top: 24px;
    border-top: 1px solid var(--settings-border);
  }
  .feature-section h3 {
    margin-bottom: 5px;
  }
  .switch-list {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
  }
  .switch-list > * + * {
    border-top: 1px solid var(--settings-border);
  }
  .switch-list .q-toggle,
  .feature-failure {
    display: flex;
    width: 100%;
    justify-content: space-between;
    align-items: center;
    gap: 16px;
    padding: 15px 0;
    min-height: 52px;
  }
  .switch-list .q-toggle__label {
    padding: 0;
    line-height: 1.45;
    overflow-wrap: anywhere;
  }
  .switch-copy {
    display: grid;
    gap: 4px;
  }
  .switch-copy strong {
    font-size: 15px;
    font-weight: 550;
  }
  .switch-copy span {
    font-size: 13px;
    color: var(--settings-muted);
  }
  .feature-failure {
    color: var(--q-warning);
  }
  .backup-layout .q-banner {
    overflow-wrap: anywhere;
  }
  .backup-layout .q-item__label {
    overflow-wrap: anywhere;
  }
  @container system-settings (max-width: 860px) {
    .fields.three {
      grid-template-columns: minmax(0, 1fr);
    }
    .settings-tabs .q-tab__icon {
      display: none;
    }
  }
  @container system-settings (max-width: 690px) {
    .settings-tabs {
      display: none;
    }
    .section-select {
      display: flex;
    }
    .fields {
      grid-template-columns: minmax(0, 1fr);
      gap: 16px;
    }
    .settings-panel {
      margin-top: 16px;
    }
    .form-actions .q-btn {
      flex: 1;
    }
    .section-title {
      margin-bottom: 19px;
    }
    .section-title p {
      font-size: 13px;
    }
  }
}
</style>
