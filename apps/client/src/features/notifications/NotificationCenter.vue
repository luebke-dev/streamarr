<template>
  <q-btn flat dense round icon="mdi-bell-outline" :aria-label="t('inbox.title')">
    <q-badge v-if="unread" floating rounded color="primary">{{
      unread > 99 ? '99+' : unread
    }}</q-badge>
    <q-menu
      v-model="open"
      anchor="bottom right"
      self="top right"
      :offset="[0, 10]"
      class="inbox-panel"
    >
      <div class="row items-center q-px-md q-py-sm">
        <strong class="text-subtitle1 text-weight-bold">{{ t('inbox.title') }}</strong
        ><q-space />
        <q-btn
          flat
          round
          dense
          icon="mdi-check-all"
          :disable="!unread"
          :aria-label="t('inbox.all')"
          @click="change(() => inbox.readAll())"
          ><q-tooltip>{{ t('inbox.all') }}</q-tooltip></q-btn
        >
        <q-btn
          flat
          round
          dense
          icon="mdi-refresh"
          :aria-label="t('inbox.refresh')"
          @click="refresh"
        />
      </div>
      <q-separator />
      <q-linear-progress v-if="busy" indeterminate />
      <div v-if="failed" class="q-pa-md text-negative">{{ t('inbox.error') }}</div>
      <q-list separator>
        <q-item v-for="s in sessions" :key="s.session_id">
          <q-item-section avatar
            ><q-icon color="primary" name="mdi-controller-classic"
          /></q-item-section>
          <q-item-section
            ><q-item-label>{{ s.title }}</q-item-label
            ><q-item-label caption>{{
              t(isParkedGame(s) ? 'viewingHistory.parkedGame' : 'viewingHistory.remoteGame')
            }}</q-item-label></q-item-section
          >
          <q-item-section side
            ><div class="row no-wrap">
              <q-btn
                v-if="canJoinGame(s)"
                flat
                dense
                round
                color="primary"
                icon="mdi-play"
                :aria-label="t('viewingHistory.joinGame')"
                @click="join(s)"
              />
              <q-btn
                flat
                dense
                round
                icon="mdi-stop"
                :aria-label="t('inbox.end')"
                @click="stop(s)"
              /></div
          ></q-item-section>
        </q-item>
        <template v-for="item in entries" :key="item.guid">
          <q-item clickable @click="expand(item)" :aria-expanded="selected === item.guid">
            <q-item-section avatar
              ><q-icon
                :name="item.read_at ? 'mdi-email-open-outline' : 'mdi-email'"
                :color="item.read_at ? 'grey-6' : 'primary'"
            /></q-item-section>
            <q-item-section>
              <q-item-label :class="{ 'text-weight-bold': !item.read_at }">{{
                item.subject
              }}</q-item-label>
              <q-item-label caption>{{ new Date(item.created_at).toLocaleString() }}</q-item-label>
            </q-item-section>
            <q-item-section side
              ><q-btn
                flat
                dense
                round
                icon="mdi-delete-outline"
                :aria-label="t('viewingHistory.delete')"
                @click.stop="change(() => inbox.remove(item.guid))"
            /></q-item-section>
          </q-item>
          <div v-if="selected === item.guid && detail" class="q-px-md q-pb-md inbox-body">
            {{
              notice ? t('viewingHistory.idleGame', { minutes: notice.minutes }) : detail.message
            }}
            <q-btn
              v-if="canJoinGame(notice?.session)"
              flat
              color="primary"
              :label="t('viewingHistory.joinGame')"
              @click="join(notice.session)"
            />
          </div>
        </template>
      </q-list>
      <p
        v-if="!entries.length && !sessions.length && !busy && !failed"
        class="q-pa-lg text-center text-grey"
      >
        {{ t('inbox.empty') }}
      </p>
      <q-btn
        v-if="entries.length >= limit"
        flat
        class="full-width"
        :label="t('viewingHistory.loadMore')"
        @click="loadMore"
      />
    </q-menu>
  </q-btn>
</template>
<script setup>
import { ref, computed, watch, onBeforeUnmount } from 'vue'
import { useQuasar } from 'quasar'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useAuthStore } from 'src/shared/session/auth'
import { useWebSocket } from 'src/shared/api/useWebSocket'
import { inbox, gameNotice } from 'src/features/notifications/inbox'
import {
  activeGames,
  canJoinGame,
  endOwnGame,
  gameRoute,
  isParkedGame,
  localGameSession,
} from 'src/features/gaming/sessions/gameSessions'
const q = useQuasar(),
  router = useRouter(),
  auth = useAuthStore(),
  ws = useWebSocket()
const { t } = useI18n()
const open = ref(false),
  unread = ref(0),
  limit = ref(25),
  entries = ref([]),
  sessions = ref([])
const selected = ref(null),
  detail = ref(null),
  failed = ref(false),
  busy = ref(false)
const account = computed(() => auth.isLoggedIn && auth.user?.guid)
const notice = computed(() => gameNotice(detail.value, sessions.value))
let revision = 0,
  timer
function loadMore() {
  limit.value += 25
  return refresh()
}
async function refresh() {
  const rev = ++revision
  if (!account.value) return
  busy.value = open.value
  failed.value = false
  try {
    const [count, items, games] = await Promise.all([
      inbox.count(),
      open.value ? inbox.list(limit.value) : [],
      open.value && auth.gamingEnabled !== false ? activeGames(false).catch(() => []) : [],
    ])
    if (rev !== revision) return
    unread.value = count
    entries.value = items
    sessions.value = games.filter((game) => game.session_id !== localGameSession.value)
  } catch {
    if (rev === revision) failed.value = true
  } finally {
    if (rev === revision) busy.value = false
  }
}
function schedule() {
  clearTimeout(timer)
  timer = setTimeout(refresh, 200)
}
watch(
  account,
  () => {
    open.value = false
    selected.value = detail.value = null
    sessions.value = []
    entries.value = []
    unread.value = 0
    limit.value = 25
    void refresh()
  },
  { immediate: true, flush: 'sync' },
)
watch(open, (value) => {
  if (!value) {
    selected.value = detail.value = null
    limit.value = 25
  }
  void refresh()
})
async function change(action) {
  const owner = account.value
  if (!owner) return
  try {
    await action()
    if (owner === account.value) await refresh()
  } catch {
    if (owner === account.value) failed.value = true
  }
}
async function expand(item) {
  detail.value = null
  selected.value = selected.value === item.guid ? null : item.guid
  if (!selected.value) return
  const owner = account.value
  await change(async () => {
    const result = await (item.read_at ? inbox.detail(item.guid) : inbox.read(item.guid))
    if (selected.value === item.guid && owner === account.value) detail.value = result
  })
}
function join(session) {
  if (localGameSession.value || !canJoinGame(session)) return
  open.value = false
  void router.push(gameRoute(session))
}
function stop(session) {
  const owner = account.value
  q.dialog({ title: t('inbox.end'), message: session.title, cancel: true }).onOk(() => {
    if (owner === account.value) void change(() => endOwnGame(session.session_id))
  })
}
ws.onGlobalEvent('inbox_changed', schedule)
ws.onReconnected(schedule)
window.addEventListener('focus', schedule)
onBeforeUnmount(() => {
  revision++
  clearTimeout(timer)
  window.removeEventListener('focus', schedule)
  ws.offGlobalEvent('inbox_changed', schedule)
  ws.offReconnected(schedule)
})
</script>
<style>
.inbox-panel {
  width: min(410px, 94vw);
  max-height: min(72vh, 640px);
  border-radius: 16px;
}
.inbox-panel .inbox-body {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
