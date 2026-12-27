<template>
  <component
    :is="embedded ? 'section' : QPage"
    class="service-list"
    :class="{ 'admin-config': !embedded && !personal, 'personal-list': personal }"
  >
    <div v-if="embedded && !personal" class="row items-center q-mb-md q-gutter-sm">
      <h3 class="text-h6 q-my-none col">{{ title }}</h3>
      <q-btn
        v-if="addLabel"
        round
        flat
        icon="mdi-plus"
        :aria-label="addLabel"
        :disable="disableAdd"
        @click="emit('add')"
      />
    </div>
    <q-page-sticky v-else-if="personal && addLabel" position="bottom-right" class="personal-add">
      <FloatingAddButton
        :label="addLabel"
        :loading="adding"
        :disable="disableAdd"
        @click="emit('add')"
      />
    </q-page-sticky>
    <FloatingAddButton
      v-else-if="addLabel"
      :label="addLabel"
      :disable="disableAdd"
      @click="emit('add')"
    />
    <q-banner v-if="error" rounded role="alert" class="bg-grey-10 text-warning q-mb-md">{{
      error
    }}</q-banner>
    <section :aria-label="title" :aria-busy="loading">
      <slot name="header" />
      <div
        v-if="sortFields.length && (remote || alwaysShowTools || rows.length > 3 || filter)"
        class="tools"
      >
        <q-input
          v-model="filter"
          :debounce="remote ? 250 : 0"
          :maxlength="remote ? 256 : undefined"
          :label="t('common.search')"
          outlined
          dark
          dense
          clearable
        >
          <template #prepend><q-icon name="mdi-magnify" size="20px" /></template>
        </q-input>
        <q-btn flat round icon="mdi-sort" :aria-label="sortLabel">
          <q-menu dark auto-close>
            <q-list>
              <q-item
                v-for="field in sortFields"
                :key="field.key"
                clickable
                :active="field.key === sortBy"
                @click="sort(field.key)"
              >
                <q-item-section>{{ t(field.label) }}</q-item-section>
                <q-item-section side v-if="field.key === sortBy">
                  <q-icon :name="descending ? 'mdi-arrow-down' : 'mdi-arrow-up'" />
                </q-item-section>
              </q-item>
            </q-list>
          </q-menu>
        </q-btn>
      </div>
      <q-skeleton v-if="loading && !rows.length" dark height="86px" class="rounded-borders" />
      <p
        v-else-if="emptyLabel && !rows.length && !error && !filter"
        role="status"
        class="text-grey-5 q-py-md q-ma-none"
      >
        {{ emptyLabel }}
      </p>
      <p
        v-else-if="!error && filter && !filteredRows.length"
        role="status"
        class="text-grey-5 q-py-md q-ma-none"
      >
        {{ noResults }}
      </p>
      <q-list
        v-if="filteredRows.length"
        dark
        :class="remote && !personal ? 'admin-directory' : 'clients'"
      >
        <slot v-for="row in visibleRows" :key="row.key ?? row.guid" :row="row" />
      </q-list>
      <PageEndTrigger
        v-if="visibleRows.length < filteredRows.length"
        :key="limit"
        @load="limit += pageSize"
      />
      <slot v-else name="more" />
    </section>
    <slot name="dialogs" />
  </component>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { QPage } from 'quasar'
import { useI18n } from 'vue-i18n'
import FloatingAddButton from 'src/shared/components/lists/FloatingAddButton.vue'
import PageEndTrigger from 'src/shared/components/PageEndTrigger.vue'
import { useRowFilter } from 'src/shared/composables/useResourceList'
import { sortClientRows } from 'src/shared/composables/useCachedClientPagination'

const props = defineProps({
  embedded: Boolean,
  personal: Boolean,
  adding: Boolean,
  pageSize: { type: Number, default: 0 },
  remote: Boolean,
  alwaysShowTools: Boolean,
  title: { type: String, required: true },
  addLabel: String,
  disableAdd: Boolean,
  loading: Boolean,
  error: String,
  rows: { type: Array, required: true },
  sortFields: { type: Array, default: () => [] },
  sortLabel: String,
  noResults: String,
  emptyLabel: { type: String, required: true },
  initialSort: String,
})
const emit = defineEmits(['add', 'query'])
const { t } = useI18n()
const sortBy = ref(props.initialSort)
const descending = ref(props.initialSort === 'created_at' && props.remote)
const sorted = computed(() => sortClientRows(props.rows, sortBy.value, descending.value))
const { filter, filteredRows: matches } = useRowFilter(sorted, (row) =>
  [row.label, row.type, row.host, row.searchTerms].join(' '),
)
const filteredRows = computed(() => (props.remote ? props.rows : matches.value))
const limit = ref(props.pageSize)
const visibleRows = computed(() =>
  limit.value ? filteredRows.value.slice(0, limit.value) : filteredRows.value,
)
watch([filter, sortBy, descending], ([text, field, desc]) => {
  limit.value = props.pageSize
  if (props.remote) emit('query', { search: text?.trim() || '', order_by: field, order_desc: desc })
})
function sort(key) {
  descending.value = key === sortBy.value ? !descending.value : key === 'created_at'
  sortBy.value = key
}
</script>
<style scoped lang="scss">
.service-list {
  --inset: clamp(14px, 3vw, 22px);
  :deep(.q-btn:not(.q-btn--round)) {
    border-radius: 9px;
  }
}
.personal-list:where(.q-page) {
  width: min(100%, 980px);
  margin-inline: auto;
  padding: clamp(16px, 3vw, 36px);
}
.personal-list {
  padding-bottom: calc(96px + env(safe-area-inset-bottom, 0px));
}
// QPageSticky tracks the full footer, including the mini player and mobile tabs.
.personal-add {
  z-index: 20;
  margin: 0 calc(20px + env(safe-area-inset-right, 0px)) 20px 0;
  :deep(.floating-add-button) {
    position: relative;
    inset: auto;
  }
}
.tools {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
  .q-field {
    flex: 1;
    min-width: 0;
    max-width: 540px;
  }
  :deep(.q-field__control) {
    border-radius: 9px;
  }
}
.clients {
  display: grid;
  gap: 16px;
  grid-template-columns: minmax(0, 1fr);
}
</style>
