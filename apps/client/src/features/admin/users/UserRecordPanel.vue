<template>
  <AdminPanel :title="title" :icon="icon" :count="total" class="user-records">
    <template v-if="collapsible" #extra>
      <button
        type="button"
        class="record-toggle"
        :aria-label="title"
        :aria-expanded="open"
        @click="toggle"
      >
        <q-icon size="23px" :name="open ? 'mdi-chevron-up' : 'mdi-chevron-down'" />
      </button>
    </template>
    <q-resize-observer @resize="({ width }) => (compact = width < 756)" />
    <div v-if="error" class="access-body text-warning" role="alert">
      {{ t('adminUserPage.sectionFailed') }}
    </div>
    <template v-else-if="open"
      ><div v-if="!page" class="access-body"><q-skeleton height="60px" /></div>
      <p v-else-if="!page.total" class="access-body access-note">{{ empty }}</p>
      <q-table
        v-else
        v-model:pagination="pagination"
        :rows="page.rows"
        :columns="columns"
        row-key="guid"
        flat
        dark
        class="bg-transparent"
        :grid="compact"
        :hide-bottom="page.total <= 10"
        :rows-per-page-options="compact ? [pagination.rowsPerPage] : [10, 25, 50]"
        :loading="loading && paged && page.number !== pagination.page"
        wrap-cells
        @request="requestPage"
      >
        <template #body-cell="cell">
          <q-td :props="cell">
            <slot :name="cell.col.name" :row="cell.row" :value="cell.value">{{
              cell.value ?? '—'
            }}</slot>
          </q-td>
        </template>
        <template #item="{ row, cols }">
          <dl class="record">
            <div v-for="column in cols" :key="column.name">
              <dt>{{ column.label }}</dt>
              <dd>
                <slot :name="column.name" :row="row" :value="column.value">{{
                  column.value ?? '—'
                }}</slot>
              </dd>
            </div>
          </dl>
        </template>
      </q-table>
    </template>
  </AdminPanel>
</template>
<script setup>
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import AdminPanel from 'src/features/admin/common/AdminPanel.vue'

const props = defineProps({
  userGuid: { type: String, required: true },
  title: { type: String, required: true },
  empty: { type: String, required: true },
  icon: { type: String, required: true },
  columns: { type: Array, required: true },
  read: { type: Function, required: true },
  paged: Boolean,
  collapsible: Boolean,
  preload: Boolean,
})
const emit = defineEmits(['count'])
const { t } = useI18n()
const compact = ref(true)
const open = ref(!props.collapsible)
function toggle() {
  open.value = !open.value
  if (open.value && !props.preload && !loading.value) void refresh()
}
const pagination = ref({ page: 1, rowsPerPage: 10, ...(props.paged ? { rowsNumber: 0 } : {}) })
const {
  data: page,
  loading,
  error,
  refresh,
} = useAsyncResource(async () => {
  const { page: number, rowsPerPage: size } = pagination.value
  const result = await props.read(props.userGuid, number, size, pagination.value)
  const rows = props.paged ? result.items : result
  return { number, rows, total: props.paged ? result.total : rows.length }
})
const total = computed(() => (error.value ? undefined : page.value?.total))
watch(total, (count) => emit('count', count))
watch(page, (data) => {
  if (!props.paged) return
  const { rowsPerPage } = pagination.value
  const last = Math.max(1, Math.ceil(data.total / rowsPerPage))
  pagination.value = {
    ...pagination.value,
    rowsNumber: data.total,
    page: Math.min(data.number, last),
  }
  if (data.number > last && data.total) void refresh()
})
function requestPage({ pagination: requested }) {
  if (!props.paged) return
  pagination.value = requested
  void refresh()
}
usePageRefresh(refresh, 60000, {
  immediate: true,
  enabled: () => (open.value || props.preload || !!error.value) && !loading.value,
})
</script>
<style scoped lang="scss">
.record-toggle {
  display: grid;
  place-items: center;
  width: 40px;
  height: 40px;
  color: #ced7e5;
  border: 0;
  background: transparent;
  cursor: pointer;
  border-radius: 9px;
  &:after {
    content: '';
    position: absolute;
    inset: 0;
  }
  &:hover,
  &:focus-visible {
    background: #ffffff0d;
  }
}
.user-records {
  :deep(.panel-top) {
    position: relative;
  }
  :deep(.record-tag) {
    display: inline-block;
    max-width: 100%;
    background: #ffffff0d;
    border-radius: 6px;
    padding: 3px 7px;
    color: #cee1fa;
    font-size: 12px;
    line-height: 1.35;
    white-space: normal;
    margin: 2px 3px 2px 0;
    &.good {
      background: #1b9f5026;
      color: #7ee8b2;
    }
    &.bad {
      background: #fc53531a;
      color: #ffa6a1;
    }
  }

  overflow-wrap: anywhere;
  :deep(.q-table td),
  :deep(.q-table th) {
    padding: 9px 10px;
  }
  :deep(.q-table__bottom) {
    padding: 5px 8px;
    gap: 4px;
  }
  :deep(.q-btn__content) {
    max-width: 100%;
  }
}
.record {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  width: 100%;
  margin: 0;
  padding: 12px var(--pad) 16px;
  + .record {
    border-top: 1px solid #ffffff14;
  }
  > div:first-child {
    grid-column: 1/-1;
  }
  dt {
    font-size: 12px;
    color: #b6bbc3;
  }
  dd {
    margin: 2px 0 0;
    min-width: 0;
  }
  :deep(.row.no-wrap > div:last-child) {
    min-width: 0;
  }
  :deep(.q-btn) {
    max-width: 100%;
  }
  @container panel (min-width:500px) {
    grid-template-columns: repeat(auto-fit, minmax(135px, 1fr));
  }
}
</style>
