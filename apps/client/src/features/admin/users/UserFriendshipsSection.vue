<template>
  <UserRecordPanel
    :title="t('adminUserPage.friendships')"
    :empty="t('adminUserPage.noFriendships')"
    icon="mdi-account-group"
    :user-guid="userGuid"
    :read="getUserFriendships"
    :columns="columns"
  >
    <template #friend="props">
      <div class="row items-center no-wrap q-gutter-sm">
        <UserAvatar :user="getFriend(props.row)" size="32px" />
        <div>
          <div class="text-weight-medium">
            {{ getFriend(props.row).first_name }} {{ getFriend(props.row).last_name }}
          </div>
          <div class="text-caption text-grey">{{ getFriend(props.row).email }}</div>
        </div>
      </div>
    </template>

    <template #status="{ value }">
      <span class="record-tag" :class="{ good: value === 'accepted', bad: value === 'blocked' }">{{
        t('adminUserPage.friendStates.' + value, value)
      }}</span>
    </template>
    <template #direction="{ row }">
      {{ t(row.requester.guid === userGuid ? 'adminUserPage.sent' : 'adminUserPage.received') }}
    </template>
  </UserRecordPanel>
</template>
<script setup>
import UserRecordPanel from './UserRecordPanel.vue'
import { getUserFriendships } from 'src/features/admin/access/accessAdminService'
import UserAvatar from 'src/shared/components/UserAvatar.vue'
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps({ userGuid: { type: String, required: true } })

const { t } = useI18n()

const columns = computed(() => [
  {
    name: 'friend',
    label: t('adminUserPage.friend'),
    field: 'guid',
    align: 'left',
    sortable: false,
  },
  { name: 'status', label: t('adminUserPage.friendshipStatus'), field: 'status', align: 'center' },
  {
    name: 'direction',
    label: t('adminUserPage.friendshipDirection'),
    field: 'guid',
    align: 'center',
    sortable: false,
  },
])

const getFriend = (row) => {
  return String(row.requester.guid) === String(props.userGuid) ? row.addressee : row.requester
}
</script>
