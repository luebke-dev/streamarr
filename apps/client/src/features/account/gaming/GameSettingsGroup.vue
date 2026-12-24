<template>
  <section class="game-options">
    <div class="group-heading">
      <h2>{{ title }}</h2>
      <slot name="actions" />
    </div>
    <q-list class="options-list">
      <slot />
    </q-list>
  </section>
</template>

<script setup>
defineProps({ title: { type: String, required: true } })
</script>

<style lang="scss" scoped>
.game-options + .game-options {
  margin-top: 22px;
}
.group-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  min-height: 32px;
  margin-bottom: 8px;
}
h2 {
  margin: 0;
  letter-spacing: 0;
  font-size: 16px;
  line-height: 1.4;
  font-weight: 600;
}
.options-list {
  border: 1px solid var(--line);
  border-radius: 16px;
  background: #101113;
  overflow: hidden;
  :deep(.q-expansion-item + .q-expansion-item) {
    border-top: 1px solid var(--line);
  }
  :deep(.q-expansion-item__container > .q-item) {
    min-height: 60px;
    padding: 14px clamp(14px, 2vw, 20px);
    font-weight: 500;
    font-size: 15px;
    .q-item__section--avatar {
      min-width: 40px;
      color: var(--accent);
    }
    .q-item__label--caption {
      color: var(--muted);
      margin-top: 5px;
      font-size: 13px;
      font-weight: 400;
      overflow-wrap: anywhere;
    }
    .q-expansion-item__toggle-icon {
      color: var(--muted);
    }
    &:focus-visible {
      box-shadow: inset 0 0 0 2px var(--accent);
    }
  }
  :deep(.q-expansion-item--expanded > .q-expansion-item__container > .q-item) {
    background: #162232;
    color: #d7eaff;
  }
  :deep(.q-expansion-item__content > .q-pa-md) {
    padding: clamp(16px, 2vw, 22px);
  }
  :deep(.q-expansion-item__content .q-toggle:not(.q-toggle--dense)) {
    margin-left: -9px;
  }
  :deep(.q-expansion-item__content .q-toggle--dense) {
    min-height: 38px;
  }
  :deep(.q-btn-toggle) {
    background: #070809;
    border: 1px solid var(--line);
    padding: 3px;
    border-radius: 12px;
    box-shadow: none;
    flex-wrap: wrap;
    gap: 2px;
    .q-btn {
      flex: 1 1 auto;
      padding: 6px 12px;
    }
    .q-btn[aria-pressed='true'],
    .q-btn.bg-primary {
      color: var(--accent) !important;
      background: #19304a !important;
    }
  }
  @media (max-width: 480px) {
    :deep(.q-expansion-item__container > .q-item .q-item__section--side) {
      min-width: 0;
      padding-right: 12px;
    }
    :deep(.q-expansion-item__container > .q-item .q-item__section--side:last-child) {
      padding: 0 0 0 8px;
    }
  }
}
</style>
