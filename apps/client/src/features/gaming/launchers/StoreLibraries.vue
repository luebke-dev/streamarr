<template>
  <div class="store-libraries">
    <q-linear-progress v-if="busy" indeterminate />
    <q-banner v-if="failed" class="rounded-borders text-warning bg-grey-10" role="alert">{{
      t('stores.failure')
    }}</q-banner>
    <q-banner v-else-if="changed" class="rounded-borders text-warning bg-grey-10" role="alert">
      {{ t('stores.changed') }}
    </q-banner>
    <p v-else-if="!rows.length && !busy" class="text-grey-5">{{ t('stores.empty') }}</p>
    <q-list separator>
      <q-expansion-item
        v-for="row in rows"
        :key="row.store"
        group="accounts"
        header-class="q-px-none"
        :model-value="selected === row.store"
        @update:model-value="select($event ? row.store : '')"
      >
        <template #header>
          <q-item-section avatar
            ><GameLauncherIcon :launcher="row.store" class="icon"
          /></q-item-section>
          <q-item-section>
            <q-item-label>{{ row.title }}</q-item-label>
            <q-item-label caption
              >{{ t('stores.status.' + row.status)
              }}<span v-if="row.games.length">
                · {{ t('stores.count', { count: row.games.length }) }}</span
              ></q-item-label
            >
          </q-item-section>
        </template>
        <div class="q-pb-md q-gutter-y-sm" v-if="selected === row.store">
          <div class="text-grey-5" v-if="row.refreshed_at">
            {{ t('stores.last', { when: dateTime(row.refreshed_at) }) }}
          </div>
          <p v-if="row.host">{{ t('stores.host', { host: row.host }) }}</p>
          <template v-if="!owner">
            <q-toggle
              v-if="row.share_with_admin || ['ready', 'partial'].includes(row.status)"
              :model-value="row.share_with_admin"
              :disable="busy"
              :label="t('stores.share')"
              dense
              @update:model-value="run(() => shareLibrary(row, $event))"
            />
            <p class="text-caption text-grey-5">
              {{ t(row.store === 'steam' ? 'stores.steam' : 'stores.direct') }}
            </p>
            <q-form v-if="row.store === 'steam'" class="q-gutter-sm" @submit.prevent="sync(row)">
              <q-input
                outlined
                dense
                v-model.trim="steamId"
                :label="t('stores.steamId')"
                autocomplete="off"
                inputmode="numeric"
                maxlength="17"
              />
              <q-input
                outlined
                dense
                v-model="key"
                type="password"
                :label="t('stores.key')"
                autocomplete="new-password"
                maxlength="96"
              />
              <q-btn
                type="submit"
                unelevated
                no-caps
                color="primary"
                :disable="busy || !validSteam"
                :label="syncLabel(row)"
              />
            </q-form>
            <div class="row q-gutter-sm">
              <q-btn
                v-if="row.store !== 'steam'"
                unelevated
                color="primary"
                no-caps
                :disable="busy"
                :label="
                  t(
                    pending(row)
                      ? 'stores.open'
                      : connected(row)
                        ? 'stores.refreshOpen'
                        : 'stores.connectOpen',
                  )
                "
                @click="sync(row)"
              />
              <q-btn
                v-if="connected(row)"
                flat
                no-caps
                color="negative"
                :disable="busy"
                :label="t('stores.disconnect')"
                @click="disconnect(row)"
              />
            </div>
          </template>
          <template v-if="row.games.length">
            <q-input dense outlined clearable v-model="query" :placeholder="t('common.search')" />
            <q-virtual-scroll
              :items="filtered(row)"
              class="entries"
              :virtual-scroll-item-size="72"
              v-slot="{ item }"
            >
              <q-item :key="item.ref" class="q-px-none">
                <q-item-section>
                  <q-item-label>{{ item.title }}</q-item-label>
                  <q-item-label caption
                    >{{ t('stores.access.' + item.access) }} ·
                    {{
                      t(
                        item.installed === null
                          ? 'stores.unsure'
                          : item.installed
                            ? 'stores.installed'
                            : 'stores.absent',
                      )
                    }}</q-item-label
                  >
                  <q-item-label
                    caption
                    v-for="build in item.builds"
                    :key="build.game_guid + build.release"
                  >
                    {{
                      t('stores.server', {
                        host: build.host,
                        edition: build.edition,
                        release: build.release,
                      })
                    }}
                    <div v-if="build.separate">{{ t('stores.separate') }}</div>
                    <q-btn
                      v-else-if="!owner && build.assigned && item.access !== 'unknown'"
                      :to="{ name: 'media-detail', params: { guid: build.game_guid } }"
                      dense
                      color="primary"
                      flat
                      no-caps
                      icon-right="mdi-chevron-right"
                      :label="t('stores.detail')"
                    />
                  </q-item-label>
                </q-item-section>
                <q-item-section v-if="!owner && item.target" side>
                  <q-btn
                    round
                    flat
                    icon="mdi-play"
                    :disable="busy"
                    :aria-label="t('launchers.open', { title: item.title })"
                    @click="emit('launch', row.store, item)"
                  />
                </q-item-section>
              </q-item>
            </q-virtual-scroll>
          </template>
        </div>
      </q-expansion-item>
    </q-list>
  </div>
</template>
<script setup>
import { computed, onMounted, ref } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { usePageRefresh } from 'src/shared/composables/usePageRefresh'
import GameLauncherIcon from './GameLauncherIcon.vue'
import {
  storeLibraries,
  collectLibrary,
  refreshLibrary,
  shareLibrary,
  disconnectLibrary,
} from './storeLibrariesService'

const props = defineProps({ owner: { type: String, default: '' } })
const emit = defineEmits(['launch'])
const { t, locale } = useI18n()
const $q = useQuasar()
const rows = ref([])
const selected = ref('')
const query = ref('')
const steamId = ref('')
const key = ref('')
const busy = ref(false)
const failed = ref(false)
const changed = ref(false)
const validSteam = computed(
  () => /^[1-9][0-9]{16}$/.test(steamId.value) && /^[a-z\d]{8,96}$/i.test(key.value),
)
const connected = (row) => row.status !== 'disconnected'
const pending = (row) => ['login', 'pending'].includes(row.status)
const dateTime = (value) => new Date(value).toLocaleString(locale.value)
const syncLabel = (row) => t(connected(row) ? 'stores.refresh' : 'stores.connect')
function select(store) {
  selected.value = store
  query.value = ''
  key.value = ''
  steamId.value = ''
}
function filtered(row) {
  const q = query.value?.trim().toLowerCase()
  return q
    ? row.games.filter(
        (entry) => entry.title.toLowerCase().includes(q) || entry.ref.toLowerCase().includes(q),
      )
    : row.games
}
async function run(action) {
  if (busy.value) return false
  busy.value = true
  failed.value = false
  try {
    if (action) {
      changed.value = false
      try {
        await action()
      } catch (error) {
        if (error.response?.status !== 409) throw error
        changed.value = true
      }
    }
    rows.value = await storeLibraries(props.owner)
    return !changed.value
  } catch {
    failed.value = true
    rows.value = []
    return false
  } finally {
    busy.value = false
  }
}
async function sync(row) {
  const steam = { key: key.value, steam_id: steamId.value }
  key.value = ''
  if (
    (pending(row) || (await run(() => refreshLibrary(row.store, steam)))) &&
    row.store !== 'steam'
  )
    emit('launch', row.store)
}
function disconnect(row) {
  $q.dialog({
    title: t('stores.disconnect'),
    message: t('stores.confirm', { store: row.title }),
    ok: { label: t('stores.disconnect'), color: 'negative', noCaps: true },
    cancel: { label: t('common.cancel'), flat: true, noCaps: true },
    focus: 'cancel',
  }).onOk(() => run(() => disconnectLibrary(row.store)))
}
async function collect() {
  const todo = rows.value.filter(pending)
  await run(async () => {
    await Promise.all(todo.map((row) => collectLibrary(row.store)))
  })
}
onMounted(async () => {
  if ((await run()) && !props.owner && rows.value.some(pending)) await collect()
})
usePageRefresh(props.owner ? () => run() : collect, props.owner ? 30000 : 5000, {
  enabled: () => !busy.value && (props.owner || failed.value || rows.value.some(pending)),
})
</script>
<style scoped>
.store-libraries {
  overflow-wrap: anywhere;
}
.icon {
  width: 32px;
  height: 32px;
}
.entries {
  max-height: min(42dvh, 460px);
}
</style>
