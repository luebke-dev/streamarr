<template>
  <div class="access-stack">
    <AdminPanel :title="t('adminUserPage.activityStats')" icon="mdi-chart-bar">
      <div class="access-body">
        <p v-if="error" class="text-warning" role="alert">{{ t('adminUserPage.sectionFailed') }}</p>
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
import { useAsyncResource } from 'src/shared/composables/useAsyncResource'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import { getUserStats } from 'src/features/admin/access/accessAdminService'
import AdminPanel from 'src/features/admin/common/AdminPanel.vue'
import EntryMetrics from 'src/shared/components/lists/EntryMetrics.vue'
import UserViewingHistorySection from './UserViewingHistorySection.vue'
import UserInvitesSection from './UserInvitesSection.vue'
import UserFriendshipsSection from './UserFriendshipsSection.vue'
import UserListsSection from './UserListsSection.vue'
import UserDownloadsSection from './UserDownloadsSection.vue'

const props = defineProps({ userGuid: { type: String, required: true } })
const { t } = useI18n()
const {
  data: stats,
  loading,
  error,
  refresh,
} = useAsyncResource(() => getUserStats(props.userGuid))
usePageRefresh(refresh, 60000, { immediate: true, enabled: () => !loading.value })
const lists = ref(null)
const invites = ref(null)
const metric = (key, value) => ({ key, label: t('adminUserPage.' + key), value: value ?? '—' })
const metrics = computed(() => [
  metric('moviesWatched', error.value ? null : stats.value?.total_movies_watched),
  metric('episodesWatched', error.value ? null : stats.value?.total_episodes_watched),
  metric('listsVisible', lists.value),
  metric('invitesCreated', invites.value),
])
</script>
<style scoped>
.stats {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}
@container panel (max-width:630px) {
  .stats {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
