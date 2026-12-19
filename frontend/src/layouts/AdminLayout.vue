<template>
  <q-layout data-tv-shell class="admin-shell" view="hHh Lpr lFf">
    <q-header class="admin-header">
      <q-toolbar>
        <q-btn
          flat
          dense
          round
          icon="mdi-menu"
          :aria-label="$t('drawer.menu')"
          @click="toggleLeftDrawer"
        />

        <q-toolbar-title class="row items-center no-wrap">
          <router-link to="/" class="admin-brand">
            <img src="/icons/streamarr.svg" width="32" height="32" alt="" />
            <span class="ellipsis">{{ settingsStore.getSiteName }}</span>
          </router-link>
          <span class="admin-breadcrumb gt-xs">{{ $t('adminDashboard.admin') }}</span>
        </q-toolbar-title>

        <q-btn
          flat
          no-caps
          icon="mdi-arrow-left"
          class="q-mr-sm"
          to="/"
          :aria-label="$t('adminMenu.home')"
          :label="$q.screen.gt.xs ? $t('adminMenu.home') : undefined"
        />

        <CouchModeButton />
        <UserMenu />
      </q-toolbar>
    </q-header>

    <q-drawer v-model="leftDrawerOpen" show-if-above bordered :width="260" :breakpoint="920">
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

      <q-banner v-if="typeof $route.query.setup === 'string'" class="bg-primary text-white">
        <q-btn
          flat
          no-caps
          icon="mdi-arrow-left"
          :label="$t('setupGuide.back')"
          :to="{ path: '/admin/setup', query: { step: $route.query.setup } }"
        />
      </q-banner>
      <router-view />
    </q-page-container>
  </q-layout>
</template>

<script setup>
import { computed, ref, onMounted } from 'vue'
import { useCouchDrawer } from 'src/composables/useCouchMode'
import CouchModeButton from 'components/CouchModeButton.vue'
import { useI18n } from 'vue-i18n'
import DrawerItem from 'components/DrawerItem.vue'
import UserMenu from 'components/UserMenu.vue'
import GlobalBanners from 'components/GlobalBanners.vue'
import FriendRequestBanner from 'components/FriendRequestBanner.vue'
import { useSettingsStore } from 'src/stores/settings'

const { leftDrawerOpen, toggleLeftDrawer } = useCouchDrawer()
const settingsStore = useSettingsStore()

const { t } = useI18n()
const filter = ref('')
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
      { to: '/admin/libraries/photos', label: 'photos', icon: 'mdi-image-multiple' },
      { to: '/admin/libraries/books', label: 'books', icon: 'mdi-book' },
    ],
  },
  {
    key: 'adminMenu.content',
    items: [
      { to: '/admin/acquisition', label: 'mediaReview', icon: 'mdi-inbox-outline' },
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
      {
        to: '/admin/transcoding',
        label: 'adminMenu.transcoding',
        icon: 'mdi-file-arrow-left-right',
      },
      { to: '/admin/game-runtimes', label: 'adminMenu.gameRuntimes', icon: 'mdi-gamepad-square' },
      { to: '/admin/link', label: 'Streamarr Link', icon: 'mdi-link-variant' },
    ],
  },
  {
    key: 'adminMenu.system',
    items: [
      { to: '/admin/settings', label: 'adminMenu.settings', icon: 'mdi-cog' },
      { to: '/admin/setup', label: 'setupGuide.title', icon: 'mdi-tune-variant' },
      { to: '/admin/downloaders', label: 'adminMenu.downloaders', icon: 'mdi-cloud-download' },
      { to: '/admin/indexers', label: 'adminMenu.indexers', icon: 'mdi-database-search' },
      { to: '/admin/metadata', label: 'adminMenu.metadata', icon: 'mdi-cloud-search' },
    ],
  },
]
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
          title: item.label === 'Streamarr Link' ? item.label : t(item.label),
        }))
        .filter((item) => (item.title + ' ' + t(group.key)).toLocaleLowerCase().includes(query)),
    }))
    .filter((group) => group.items.length)
})

onMounted(async () => {
  await Promise.all([settingsStore.fetchSiteName(), settingsStore.fetchSubscriptionSettings()])
})
</script>
