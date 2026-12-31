<template>
  <Teleport :to="hints.target || 'body'">
    <div
      class="controller-hints"
      :class="{ 'at-top': hints.top, 'player-legend': hints.player }"
      aria-hidden="true"
    >
      <span v-for="[key, label] in hints.keys" :key="key">
        <kbd :data-key="key">{{ key }}</kbd>{{ $t(label) }}
      </span>
    </div>
  </Teleport>
</template>

<script setup>
defineProps({ hints: { type: Object, required: true } })
</script>

<style scoped lang="scss">
.controller-hints {
  position: fixed;
  z-index: 6200;
  pointer-events: none;
  user-select: none;
  left: 50%;
  transform: translateX(-50%);
  bottom: calc(12px + env(safe-area-inset-bottom));
  width: max-content;
  max-width: calc(100vw - 24px);
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 6px clamp(12px, 1.4vw, 22px);
  padding: 8px 14px;
  background: rgba(15, 15, 15, 0.96);
  color: #eee;
  border: 1px solid #ffffff26;
  border-radius: 12px;
  box-shadow: 0 2px 12px #0005;
  font-size: 0.9rem;
  font-weight: 500;
  &.at-top {
    top: calc(12px + env(safe-area-inset-top));
    bottom: auto;
  }
  span {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  kbd {
    display: inline-grid;
    place-items: center;
    min-width: 1.8em;
    min-height: 1.8em;
    padding: 0 0.42em;
    border-radius: 0.95em;
    font: inherit;
    font-size: 0.87em;
    font-weight: 700;
    color: #151515;
    background: #f5f5f5;
  }
}
:global(body.tv-mode .controller-hints) {
  font-size: clamp(1rem, 1.15vw, 1.5rem);
}
@media (max-width: 680px) {
  .controller-hints {
    font-size: 0.8rem;
    padding: 6px 10px;
    &:not(.player-legend) span:nth-child(n + 4) {
      display: none;
    }
  }
}

.controller-hints.player-legend {
  position: absolute;
  top: clamp(88px, 14vh, 156px);
  bottom: auto;
  background: #07101ef2;
  max-width: min(94vw, 54em);
  font-size: clamp(0.82rem, 1.08vw, 1.05rem);
  gap: 7px 16px;
  padding: 10px 16px;
  span {
    white-space: nowrap;
  }
  kbd {
    font-variant-numeric: tabular-nums;
    &[data-key='A'] {
      background: #98e39f;
    }
    &[data-key='B'] {
      background: #ff9a94;
    }
    &[data-key='X'] {
      background: #92cdff;
    }
    &[data-key='Y'] {
      background: #ffda7a;
    }
  }
  @media (max-width: 720px), (max-height: 480px) {
    top: 66px;
    padding: 7px 10px;
    gap: 4px 10px;
    max-width: 96vw;
    font-size: 0.75rem;
  }
}
</style>
