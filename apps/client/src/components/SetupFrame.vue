<template>
  <q-page class="setup-page text-white">
    <main class="setup-shell">
      <header class="row items-center q-gutter-x-sm">
        <q-icon name="mdi-tune-variant" size="24px" color="primary" />
        <span class="text-overline">Streamarr</span>
      </header>
      <div class="row items-center justify-between q-mt-md">
        <h1 class="text-h5 q-ma-none">{{ t('setupGuide.title') }}</h1>
        <span class="text-grey-5" aria-live="polite">{{
          t('setupGuide.progress', { current: position, total: setupSteps.length })
        }}</span>
      </div>
      <q-linear-progress
        rounded
        size="5px"
        :value="position / setupSteps.length"
        class="q-mt-md q-mb-lg"
      />
      <div class="setup-grid">
        <nav :aria-label="t('setupGuide.title')">
          <details :open="!q.screen.lt.sm" ref="menu">
            <summary>{{ t('setupGuide.overview') }}</summary>
            <ol>
              <li
                v-for="(key, i) in setupSteps"
                :key="key"
                :aria-current="key === step ? 'step' : undefined"
              >
                <router-link
                  v-if="admin && adminSteps.includes(key)"
                  :to="{ path: '/admin/setup', query: { step: key } }"
                >
                  <span>{{ i + 1 }}</span
                  >{{ title(key) }}
                </router-link>
                <div v-else :class="{ muted: i + 1 !== position }">
                  <span
                    ><q-icon v-if="i + 1 < position" name="mdi-check" /><template v-else>{{
                      i + 1
                    }}</template></span
                  >{{ title(key) }}
                </div>
              </li>
            </ol>
          </details>
        </nav>
        <section class="setup-panel">
          <h2 tabindex="-1" ref="heading" class="text-h5 q-mt-none q-mb-md">{{ title(step) }}</h2>
          <slot />
        </section>
      </div>
    </main>
  </q-page>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { setupSteps, adminSteps } from './setupSteps'
const props = defineProps({ step: { type: String, required: true }, admin: Boolean })
const { t } = useI18n()
const q = useQuasar()
const position = computed(() => setupSteps.indexOf(props.step) + 1)
const labels = {
  site: 'installPage.step2Title',
  account: 'installPage.step1Title',
  confirm: 'installPage.step3Title',
}
const title = (key) => t(labels[key] || 'setupGuide.' + key)
const heading = ref(null),
  menu = ref(null)
watch(
  position,
  () => {
    if (q.screen.lt.sm) menu.value.open = false
    heading.value.focus({ preventScroll: true })
    window.scrollTo(0, 0)
  },
  { flush: 'post' },
)
</script>
<style scoped>
.setup-page {
  background: #0b0b0c;
  padding: clamp(16px, 4vw, 48px) 16px;
}
.setup-shell {
  max-width: 980px;
  margin: auto;
}
.setup-grid {
  display: grid;
  grid-template-columns: 244px minmax(0, 1fr);
  gap: 24px;
}
.setup-panel {
  background: #19191b;
  border: 1px solid #ffffff17;
  border-radius: 16px;
  padding: clamp(16px, 3vw, 32px);
  overflow-wrap: anywhere;
  min-width: 0;
}
.setup-panel h2:focus {
  outline: none;
}
summary {
  display: none;
}
ol {
  list-style: none;
  padding: 0;
  margin: 0;
}
li > * {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px;
  border-radius: 10px;
  color: inherit;
  text-decoration: none;
}
li span {
  border: 1px solid #ffffff35;
  display: grid;
  place-items: center;
  min-width: 26px;
  height: 26px;
  border-radius: 50%;
  font-size: 13px;
}
li a:hover {
  background: #ffffff12;
}
li[aria-current] > * {
  background: #ffffff12;
  font-weight: 600;
}
li[aria-current] span {
  background: var(--q-primary);
  border-color: transparent;
}
.muted {
  color: #aaaab1;
}
@media (max-width: 850px) {
  .setup-grid {
    grid-template-columns: 204px minmax(0, 1fr);
    gap: 12px;
  }
}
@media (max-width: 599px) {
  .setup-grid {
    grid-template-columns: minmax(0, 1fr);
  }
  summary {
    display: list-item;
    cursor: pointer;
    color: #ccc;
    padding: 4px 0 8px;
  }
  .setup-page {
    padding-inline: 10px;
  }
}
</style>
