<template>
  <UserRecordPanel
    :title="t('adminUserPage.downloads')"
    :empty="t('adminUserPage.noDownloads')"
    icon="mdi-download"
    :user-guid="userGuid"
    :read="getUserDownloads"
    paged
    :columns="columns"
  >
    <template #display_title="props">
      <router-link
        v-if="props.row.media_item_guid"
        :to="`/media/${props.row.media_item_guid}`"
        class="download-title"
        style="text-decoration: none"
      >
        {{ props.row.display_title }}
      </router-link>
      <span v-else>{{ props.row.display_title }}</span>
    </template>

    <template #status="{ value }">
      <span
        class="record-tag"
        :class="{
          good: ['imported', 'completed'].includes(value?.toLowerCase()),
          bad: value?.toLowerCase() === 'failed',
        }"
        >{{ t('adminDownloads.statuses.' + value?.toLowerCase(), value) }}</span
      >
    </template>
    <template #progress="props">
      <div v-if="props.value != null" class="row items-center no-wrap">
        <q-linear-progress
          :value="props.value / 100"
          :color="props.value >= 100 ? 'positive' : 'primary'"
          class="col q-mr-sm"
          size="8px"
          rounded
        />
        <span class="text-caption">{{ Number(props.value).toFixed(1) }}%</span>
      </div>
      <span v-else class="text-grey">-</span>
    </template>

    <template #created_at="props">
      {{ props.value ? new Date(props.value).toLocaleString() : '-' }}
    </template>
  </UserRecordPanel>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { getDownloadPage } from 'src/features/admin/acquisition/acquisitionAdminService'
import { downloadRows } from 'src/features/admin/acquisition/downloadRows'
import UserRecordPanel from './UserRecordPanel.vue'

defineProps({ userGuid: { type: String, required: true } })

const { t } = useI18n()

async function getUserDownloads(userGuid, page, perPage, { sortBy, descending }) {
  const { items, total } = await getDownloadPage({
    user_guid: userGuid,
    page,
    per_page: perPage,
    order_by: sortBy === 'display_title' ? 'label' : sortBy || 'created_at',
    order_desc: sortBy ? descending : true,
  })
  return { items: downloadRows(items, []), total }
}

const columns = computed(() => [
  {
    name: 'display_title',
    label: t('adminUserPage.downloadTitle'),
    field: 'display_title',
    align: 'left',
    sortable: true,
  },
  {
    name: 'status',
    label: t('adminUserPage.downloadStatus'),
    field: 'status',
    align: 'left',
    sortable: true,
  },
  {
    name: 'progress',
    label: t('adminUserPage.downloadProgress'),
    field: 'progress',
    align: 'left',
    sortable: true,
  },
  {
    name: 'created_at',
    label: t('adminUserPage.downloadCreated'),
    field: 'created_at',
    align: 'left',
    sortable: true,
  },
])
</script>
<style scoped>
.download-title {
  color: #a6ceff;
}
</style>
