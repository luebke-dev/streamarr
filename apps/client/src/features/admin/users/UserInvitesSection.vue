<template>
  <UserRecordPanel
    :title="t('adminUserPage.invites')"
    :empty="t('adminUserPage.noInvites')"
    icon="mdi-ticket-account"
    :user-guid="userGuid"
    :read="getUserInvites"
    paged
    :columns="columns"
  >
    <template #status="{ row }">
      <span class="record-tag" :class="{ good: row.is_active }">{{
        t(row.is_active ? 'adminUserPage.active' : 'adminUserPage.inactive')
      }}</span>
    </template>
    <template #uses="props"> {{ props.row.current_uses }} / {{ props.row.max_uses }} </template>

    <template #expires_at="props">
      {{ formatDate(props.row.expires_at) }}
    </template>

    <template #created_at="props">
      {{ formatDate(props.row.created_at) }}
    </template>
  </UserRecordPanel>
</template>
<script setup>
import UserRecordPanel from './UserRecordPanel.vue'
import { getUserInvites } from 'src/features/admin/access/accessAdminService'
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { formatDate as formatDateRaw } from 'src/shared/composables/useMediaFormatters'

defineProps({ userGuid: { type: String, required: true } })

const { t, locale } = useI18n()

const columns = computed(() => [
  {
    name: 'description',
    label: t('adminUserPage.inviteDescription'),
    field: 'description',
    align: 'left',
  },
  { name: 'status', label: t('adminUserPage.inviteStatus'), field: 'is_active', align: 'center' },
  { name: 'uses', label: t('adminUserPage.inviteUses'), field: 'current_uses', align: 'center' },
  {
    name: 'expires_at',
    label: t('adminUserPage.inviteExpires'),
    field: 'expires_at',
    align: 'left',
  },
  {
    name: 'created_at',
    label: t('adminUserPage.inviteCreated'),
    field: 'created_at',
    align: 'left',
  },
])

const formatDate = (dateString) =>
  formatDateRaw(dateString, { locale: locale.value, fallback: t('adminUserPage.unknown') })
</script>
