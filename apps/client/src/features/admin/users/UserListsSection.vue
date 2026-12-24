<template>
  <UserRecordPanel
    :title="t('adminUserPage.lists')"
    :empty="t('adminUserPage.noLists')"
    icon="mdi-format-list-bulleted"
    :user-guid="userGuid"
    :read="getUserLists"
    :columns="columns"
    paged
  >
    <template #visibility="{ value }">
      <span class="record-tag" :class="{ good: value === 'PUBLIC' }">{{
        t(value === 'PUBLIC' ? 'adminUserPage.listPublic' : 'adminUserPage.listPrivate')
      }}</span>
    </template>
    <template #type="{ value }">
      {{ t('adminUserPage.listKinds.' + value, value) }}
    </template>
  </UserRecordPanel>
</template>
<script setup>
import UserRecordPanel from './UserRecordPanel.vue'
import { getUserLists } from 'src/features/admin/access/accessAdminService'
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

defineProps({ userGuid: { type: String, required: true } })

const { t } = useI18n()

const columns = computed(() => [
  {
    name: 'name',
    label: t('adminUserPage.listName'),
    field: 'name',
    align: 'left',
  },
  { name: 'type', label: t('adminUserPage.listType'), field: 'list_type', align: 'center' },
  {
    name: 'visibility',
    label: t('adminUserPage.listVisibility'),
    field: 'visibility',
    align: 'center',
  },
  {
    name: 'item_count',
    label: t('adminUserPage.listItems'),
    field: 'item_count',
    align: 'center',
  },
  {
    name: 'like_count',
    label: t('adminUserPage.listLikes'),
    field: 'like_count',
    align: 'center',
  },
])
</script>
