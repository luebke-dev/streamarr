<template>
  <div v-if="selection" class="couch-selection row items-center no-wrap q-px-md q-py-sm">
    <q-icon name="mdi-controller" size="24px" color="primary" />
    <div class="col" role="status" aria-live="polite">
      <strong>{{ t('party.couch.title') }}</strong>
      <span class="q-mx-sm">·</span>
      {{
        t(selection.screens ? 'party.couch.pickSeat' : 'party.couch.pickShared', {
          n: selection.screens ? selection.index + 1 : selection.count,
        })
      }}
    </div>
    <q-btn
      v-if="$route.path !== '/games'"
      flat
      round
      dense
      icon="mdi-view-grid-outline"
      to="/games"
      :aria-label="t('party.browseGames')"
    />
    <q-btn
      flat
      round
      dense
      icon="mdi-close"
      :aria-label="t('playPage.cancel')"
      @click="party.cancelCouch"
    />
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { usePartyStore } from 'src/features/parties/party'

const party = usePartyStore()
const selection = computed(() => party.couchSelection)
const { t } = useI18n()
</script>

<style scoped>
.couch-selection {
  gap: 12px;
  background: color-mix(in srgb, var(--q-primary) 14%, var(--q-dark));
  border-bottom: 1px solid #ffffff20;
}
</style>
