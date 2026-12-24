<template>
  <q-layout data-tv-shell class="admin-shell" view="hHh Lpr lFf">
    <q-header class="admin-header">
      <q-toolbar>
        <q-btn
          v-if="canAdminister"
          flat
          dense
          round
          icon="mdi-menu"
          :aria-label="$t('drawer.menu')"
          @click="toggleLeftDrawer"
        />

        <PageToolbarTitle :title="pageTitle" :home-label="$t('adminMenu.home')" />

        <q-btn
          flat
          no-caps
          icon="mdi-arrow-left"
          class="q-mr-sm"
          to="/"
          :aria-label="$t('adminMenu.home')"
          :label="$q.screen.gt.xs ? $t('adminMenu.home') : undefined"
        />

        <AccountButton />
      </q-toolbar>
    </q-header>

    <q-drawer
      v-if="canAdminister"
      v-model="leftDrawerOpen"
      show-if-above
      bordered
      :width="260"
      :breakpoint="920"
    >
      <nav
        class="admin-nav"
        :data-tv-drawer="leftDrawerOpen ? 'inline' : 'closed'"
        :aria-label="$t('adminDashboard.admin')"
      >
        <div class="nav-search">
          <q-input
            v-model="filter"
            clearable
            dense
            outlined
            :placeholder="$t('adminDashboard.filter')"
            :aria-label="$t('adminDashboard.filter')"
            @keyup.esc="filter = ''"
          >
            <template #prepend><q-icon name="mdi-magnify" size="20px" /></template>
          </q-input>
        </div>
        <q-list v-for="group in visibleGroups" :key="group.key">
          <q-item-label header>{{ $t(group.key) }}</q-item-label>
          <DrawerItem
            v-for="item in group.items"
            :key="item.to"
            :icon="item.icon"
            :title="item.title"
            :link="item.to"
            @click="filter = ''"
          />
        </q-list>
        <div v-if="!visibleGroups.length" class="q-pa-md text-grey-5">
          {{ $t('adminDashboard.noMatches') }}
        </div>
      </nav>
    </q-drawer>

    <q-page-container>
      <!-- Global Banners -->
      <GlobalBanners />
      <FriendRequestBanner />

      <q-banner v-if="returnStep && !viaLink" class="bg-primary text-white">
        <q-btn
          flat
          no-caps
          icon="mdi-arrow-left"
          :label="$t('setupGuide.back')"
          :to="{ path: '/admin/setup', query: { step: returnStep } }"
        />
      </q-banner>
      <q-page v-if="!canAdminister" class="flex flex-center q-pa-lg">
        <q-spinner v-if="accessStatus === 'checking'" size="32px" color="primary" />
        <section v-else class="admin-direct text-center" role="status">
          <q-icon name="mdi-lan-connect" size="40px" color="primary" />
          <h1 class="text-h6 q-my-sm">
            {{
              t(accessStatus === 'blocked' ? 'adminMenu.directTitle' : 'adminMenu.linkUnavailable')
            }}
          </h1>
          <p v-if="accessStatus === 'blocked'">{{ t('adminMenu.directRequired') }}</p>
          <p class="text-grey-5">
            {{ t(canRetryDirect ? 'adminMenu.checkLocalAddress' : 'adminMenu.useLocalAddress') }}
          </p>
          <q-btn
            no-caps
            color="primary"
            icon="mdi-refresh"
            :label="t('adminMenu.retryAccess')"
            @click="retry"
          />
        </section>
      </q-page>
      <router-view v-else />
    </q-page-container>
  </q-layout>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { getInstallWizard } from 'src/features/auth/authService'
import { adminSteps } from 'src/features/setup/setupSteps'
import { useCouchDrawer } from 'src/shared/navigation/useCouchMode'
import { useI18n } from 'vue-i18n'
import DrawerItem from 'src/shared/navigation/DrawerItem.vue'
import AccountButton from 'src/features/account/AccountButton.vue'
import PageToolbarTitle from 'src/shared/navigation/PageToolbarTitle.vue'
import GlobalBanners from 'src/features/notifications/GlobalBanners.vue'
import FriendRequestBanner from 'src/features/account/social/FriendRequestBanner.vue'
import { useSettingsStore } from 'src/features/settings/settings'
import { useLinkAdministration } from 'src/features/admin/link/useLinkAdministration'

const { leftDrawerOpen, toggleLeftDrawer } = useCouchDrawer()
const settingsStore = useSettingsStore()

const { t } = useI18n()
const filter = ref('')
const route = useRoute()
const returnStep = ref('')
const {
  canAdminister,
  canRetryDirect,
  viaLink,
  status: accessStatus,
  retry,
} = useLinkAdministration()

// A bookmarked query string is not proof that this is a first-run detour.
watch(
  () => (viaLink.value ? undefined : route.query.setup),
  async (step, _, onCleanup) => {
    returnStep.value = ''
    if (!adminSteps.includes(step)) return
    let active = true
    onCleanup(() => {
      active = false
    })
    try {
      const wizard = await getInstallWizard()
      if (active && wizard?.completed === false) returnStep.value = step
    } catch {
      // A completed or unavailable wizard has no return link.
    }
  },
  { immediate: true },
)
const groups = [
  {
    key: 'adminMenu.menu',
    items: [
      { to: '/admin/', label: 'adminMenu.dashboard', icon: 'mdi-speedometer' },
      { to: '/admin/active-sessions', label: 'adminMenu.activeSessions', icon: 'mdi-monitor-eye' },
      { to: '/admin/downloads', label: 'adminMenu.downloads', icon: 'mdi-download' },
      { to: '/admin/monitor', label: 'adminMenu.monitor', icon: 'mdi-chart-timeline-variant' },
      { to: '/admin/tasks', label: 'adminMenu.tasks', icon: 'mdi-cogs' },
      { to: '/admin/logs', label: 'adminMenu.logs', icon: 'mdi-monitor-cellphone' },
    ],
  },
  {
    key: 'adminMenu.libraries',
    items: [
      { to: '/admin/libraries/movies', label: 'movies', icon: 'mdi-movie' },
      { to: '/admin/libraries/shows', label: 'shows', icon: 'mdi-television' },
      { to: '/admin/libraries/games', label: 'games', icon: 'mdi-gamepad-variant' },
      { to: '/admin/libraries/music', label: 'music', icon: 'mdi-music' },
      { to: '/admin/libraries/books', label: 'books', icon: 'mdi-book' },
      { to: '/admin/replaced', label: 'acquisition.replaced', icon: 'mdi-file-restore-outline' },
    ],
  },
  {
    key: 'adminMenu.content',
    items: [
      {
        to: '/admin/requests',
        label: 'acquisition.requests',
        icon: 'mdi-inbox-arrow-down-outline',
      },
      { to: '/admin/issues', label: 'acquisition.issues', icon: 'mdi-flag-outline' },
      { to: '/admin/missing', label: 'acquisition.missing', icon: 'mdi-magnify' },
      { to: '/admin/lists', label: 'adminMenu.lists', icon: 'mdi-format-list-bulleted' },
      { to: '/admin/smart-collections', label: 'adminMenu.smartCollections', icon: 'mdi-auto-fix' },
      { to: '/admin/overlays', label: 'adminMenu.overlays', icon: 'mdi-image-multiple' },
      {
        to: '/admin/mass-operations',
        label: 'adminMenu.massOperations',
        icon: 'mdi-pencil-box-multiple',
      },
      {
        to: '/admin/page-layouts',
        label: 'adminMenu.pageLayouts',
        icon: 'mdi-view-dashboard-edit',
      },
      { to: '/admin/banners', label: 'adminMenu.banners', icon: 'mdi-bullhorn' },
    ],
  },
  {
    key: 'adminMenu.usersSection',
    items: [
      { to: '/admin/users', label: 'adminMenu.users', icon: 'mdi-account' },
      { to: '/admin/groups', label: 'adminMenu.groups', icon: 'mdi-account-group' },
      { to: '/admin/invites', label: 'adminMenu.invites', icon: 'mdi-account-multiple-plus' },
      { to: '/admin/devices', label: 'adminMenu.devices', icon: 'mdi-monitor-cellphone' },
      { to: '/admin/parties', label: 'adminMenu.parties', icon: 'mdi-account-group' },
      { to: '/admin/packages', label: 'adminMenu.packages', icon: 'mdi-package-variant-closed' },
      { to: '/admin/vouchers', label: 'adminMenu.vouchers', icon: 'mdi-ticket-percent' },
    ],
  },
  {
    key: 'adminMenu.playbackStreaming',
    items: [
      { to: '/admin/coordinator', label: 'adminMenu.coordinator', icon: 'mdi-server-network' },
      {
        to: '/admin/game-profiles',
        label: 'adminRuntimes.title',
        icon: 'mdi-gamepad-variant-outline',
      },
      { to: '/admin/link', label: 'Streamarr Link', icon: 'mdi-link-variant' },
    ],
  },
  {
    key: 'adminMenu.system',
    items: [
      { to: '/admin/settings', label: 'adminMenu.settings', icon: 'mdi-cog' },
      { to: '/admin/downloaders', label: 'adminMenu.downloaders', icon: 'mdi-cloud-download' },
      { to: '/admin/indexers', label: 'adminMenu.indexers', icon: 'mdi-database-search' },
      { to: '/admin/metadata', label: 'adminMenu.metadata', icon: 'mdi-cloud-search' },
    ],
  },
]
const titleFor = (key) => (key === 'Streamarr Link' ? key : t(key))
const normalizedPath = (path) => path.replace(/\/$/, '')
const pageLabels = new Map(
  groups.flatMap(({ items }) => items.map(({ to, label }) => [normalizedPath(to), label])),
)
const pageTitle = computed(() => {
  const path = normalizedPath(route.path)
  const key = route.meta?.pageTitle ?? pageLabels.get(path)
  if (key) return titleFor(key)
  return t(path.startsWith('/admin/libraries/') ? 'adminMenu.libraries' : 'adminDashboard.admin')
})
const visibleGroups = computed(() => {
  const query = filter.value?.trim().toLocaleLowerCase() || ''
  return groups
    .map((group) => ({
      ...group,
      items: group.items
        .filter(
          (item) =>
            settingsStore.isSubscriptionsEnabled ||
            !['/admin/vouchers', '/admin/packages'].includes(item.to),
        )
        .map((item) => ({
          ...item,
          title: titleFor(item.label),
        }))
        .filter((item) => (item.title + ' ' + t(group.key)).toLocaleLowerCase().includes(query)),
    }))
    .filter((group) => group.items.length)
})

watch(
  canAdminister,
  async (allowed) => {
    if (!allowed || route.path === '/admin/settings') return
    await settingsStore.fetchSubscriptionSettings()
  },
  { immediate: true },
)
</script>

<style scoped>
.admin-direct {
  max-width: 28rem;
}
</style>
