<template>
  <div class="access-stack">
    <PlaybackStatistics :key="userGuid" :user-guid="userGuid" />
    <AdminPanel :title="t('adminUserPage.activityStats')" icon="mdi-chart-bar">
      <div class="access-body">
        <EntryMetrics :items="metrics" class="stats" />
      </div>
    </AdminPanel>
    <UserViewingHistorySection :user-guid="userGuid" />
    <UserDownloadsSection collapsible :user-guid="userGuid" />
    <UserListsSection collapsible preload :user-guid="userGuid" @count="lists = $event" />
    <UserInvitesSection collapsible preload :user-guid="userGuid" @count="invites = $event" />
    <UserFriendshipsSection collapsible :user-guid="userGuid" />
  </div>
</template>
<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import PlaybackStatistics from 'src/features/playback/statistics/PlaybackStatistics.vue'
import AdminPanel from 'src/features/admin/common/AdminPanel.vue'
import EntryMetrics from 'src/shared/components/lists/EntryMetrics.vue'
import UserViewingHistorySection from './UserViewingHistorySection.vue'
import UserInvitesSection from './UserInvitesSection.vue'
import UserFriendshipsSection from './UserFriendshipsSection.vue'
import UserListsSection from './UserListsSection.vue'
import UserDownloadsSection from './UserDownloadsSection.vue'

defineProps({ userGuid: { type: String, required: true } })
const { t } = useI18n()
const lists = ref(null)
const invites = ref(null)
const metric = (key, value) => ({ key, label: t('adminUserPage.' + key), value: value ?? '—' })
const metrics = computed(() => [
  metric('listsVisible', lists.value),
  metric('invitesCreated', invites.value),
])
</script>
<style scoped>
.stats {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}
</style>
