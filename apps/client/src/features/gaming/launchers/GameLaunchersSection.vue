<template>
  <section v-if="visible" class="section-container launchers" :aria-label="heading">
    <div class="section-header">
      <h4 class="section-title">{{ heading }}</h4>
      <div class="row no-wrap items-center">
        <q-btn
          v-if="installations.length && !managing"
          class="see-all-btn library-button"
          dense
          flat
          no-caps
          icon="mdi-gamepad-variant-outline"
          :label="t('launchers.installedCount', { count: installations.length })"
          :disable="!!opening"
          @click="showInstallations = true"
        />
        <q-btn
          v-if="canAdminister && items.length"
          class="see-all-btn"
          dense
          flat
          no-caps
          color="grey-4"
          :icon="managing ? 'mdi-check' : 'mdi-tune'"
          :label="t(managing ? 'launchers.done' : 'launchers.manage')"
          :aria-pressed="managing"
          :disable="loading || !!opening || failed"
          @click="toggleManagement"
        />
      </div>
    </div>
    <q-btn
      v-if="failed"
      outline
      no-caps
      icon="mdi-refresh"
      :label="t('launchers.retry')"
      @click="load"
    />
    <div v-else-if="loading" class="launcher-grid" aria-busy="true">
      <q-skeleton v-for="i in 3" :key="i" type="rect" class="launcher-tile" />
    </div>
    <p v-else-if="!items.length" class="text-grey-5">{{ t('launchers.empty') }}</p>
    <div v-else class="launcher-grid">
      <button
        v-for="item in items"
        :key="item.guid"
        class="launcher-tile"
        :class="{ 'setup-tile': !item.available }"
        :disabled="!item.available && !canAdminister"
        type="button"
        :data-couch-item="'launcher-' + item.launcher"
        :data-store="item.launcher"
        :aria-label="t(actionLabel(item), { title: item.title })"
        :aria-busy="opening === item.guid"
        @click="open(item)"
      >
        <GameLauncherIcon :launcher="item.launcher" class="brand" />
        <q-spinner v-if="opening === item.guid" class="action" size="20px" />
        <q-icon
          v-else
          :name="
            !item.available
              ? canAdminister
                ? 'mdi-plus-circle-outline'
                : 'mdi-lock-outline'
              : managing
                ? 'mdi-pencil-outline'
                : 'mdi-play-circle-outline'
          "
          class="action"
          size="22px"
        />
        <strong>{{ item.title }}</strong>
        <span v-if="!item.available">{{
          t(canAdminister ? 'launchers.setup' : 'launchers.notSetUp')
        }}</span>
        <span v-else-if="managing">{{ t('launchers.edit') }}</span>
        <span v-else-if="item.games?.length">{{
          t('launchers.installedCount', { count: item.games.length })
        }}</span>
        <span v-else>{{ t('launchers.' + (captions[item.launcher] || 'viaLutris')) }}</span>
      </button>
    </div>
    <q-dialog v-model="showInstallations" @hide="filter = ''">
      <q-card class="launcher-installations">
        <q-card-section class="row items-center no-wrap q-pb-sm">
          <h5 class="col q-ma-none">{{ t('launchers.myGames') }}</h5>
          <q-btn
            flat
            round
            dense
            icon="mdi-close"
            :aria-label="t('common.close')"
            @click="showInstallations = false"
          />
        </q-card-section>
        <q-input
          v-if="installations.length > 8"
          v-model="filter"
          dense
          outlined
          class="q-mx-md q-mb-sm"
          :placeholder="t('common.search')"
          clearable
        />
        <q-list class="scroll">
          <q-item
            v-for="{ game, launcher } in matching"
            :key="game.guid"
            :data-couch-item="'installed-' + game.guid"
            :data-installation="game.guid"
            clickable
            :disable="!!opening"
            @click="playInstallation(game, launcher)"
          >
            <q-item-section avatar
              ><GameLauncherIcon :launcher="launcher.launcher" class="installation-icon"
            /></q-item-section>
            <q-item-section>
              <q-item-label>{{ game.title }}</q-item-label>
              <q-item-label caption>{{
                game.direct ? launcher.title : t('launchers.openIn', { title: launcher.title })
              }}</q-item-label>
            </q-item-section>
            <q-item-section side>
              <q-icon
                :name="game.direct ? 'mdi-play-circle-outline' : 'mdi-open-in-app'"
                size="24px"
              />
            </q-item-section>
          </q-item>
          <q-item v-if="!matching.length"
            ><q-item-section>{{ t('launchers.noGames') }}</q-item-section></q-item
          >
        </q-list>
      </q-card>
    </q-dialog>
  </section>
</template>

<script setup>
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import GameLauncherIcon from 'src/features/gaming/launchers/GameLauncherIcon.vue'
import { useGameResume } from 'src/features/gaming/sessions/useGameResume'
import { useLinkAdministration } from 'src/features/admin/link/useLinkAdministration'
import { gameLaunchers } from 'src/features/gaming/sessions/gameSessions'
import { useAuthStore } from 'src/shared/session/auth'

const props = defineProps({ section: { type: Object, required: true }, mediaType: String })
const emit = defineEmits(['play-item', 'navigate-to-item'])
const { t } = useI18n()
const auth = useAuthStore()
const $q = useQuasar()
const router = useRouter()
const { resume, reset } = useGameResume(null, router, (key) =>
  $q.notify({ type: 'warning', message: t(key) }),
)
const heading = computed(() => props.section.title || t('launchers.title'))
const { canAdminister } = useLinkAdministration(
  () => auth.isSuperuser && props.mediaType === 'GAMES',
)
const items = ref([])
const managing = ref(false)
const showInstallations = ref(false)
const filter = ref('')
const installations = computed(() =>
  items.value.flatMap((launcher) =>
    launcher.available ? (launcher.games || []).map((game) => ({ game, launcher })) : [],
  ),
)
const matching = computed(() => {
  const term = filter.value?.trim().toLowerCase()
  return term
    ? installations.value.filter(({ game, launcher }) =>
        [game.title, launcher.title].some((value) => value.toLowerCase().includes(term)),
      )
    : installations.value
})
const loading = ref(false)
const failed = ref(false)
const opening = ref('')
const visible = computed(
  () => props.mediaType === 'GAMES' && (items.value.length || failed.value || canAdminister.value),
)
const captions = {
  steam: 'steam',
  heroic: 'heroic',
  lutris: 'lutris',
  prismlauncher: 'prism',
  'es-de': 'emulation',
  pegasus: 'emulation',
  retroarch: 'retro',
}
let generation = 0
let active = true
let fetching = false
async function load(background = false) {
  const token = ++generation
  if (background !== true) {
    reset()
    opening.value = ''
    managing.value = showInstallations.value = false
    filter.value = ''
    items.value = []
    failed.value = false
    fetching = false
    loading.value = props.mediaType === 'GAMES'
  }
  if (props.mediaType !== 'GAMES') return
  fetching = true
  try {
    const rows = await gameLaunchers()
    if (token === generation) {
      items.value = rows
      failed.value = false
      if (!installations.value.length) showInstallations.value = false
    }
  } catch {
    if (token === generation) {
      failed.value = true
      items.value = []
      showInstallations.value = false
    }
  } finally {
    if (token === generation) fetching = loading.value = false
  }
}

function refresh() {
  if (active && !document.hidden && !fetching && !opening.value && props.mediaType === 'GAMES') {
    void load(true)
  }
}

function actionLabel(item) {
  if (!item.available)
    return canAdminister.value ? 'launchers.setupLabel' : 'launchers.notSetUpLabel'
  return managing.value ? 'launchers.editLabel' : 'launchers.open'
}

function toggleManagement() {
  if (canAdminister.value && !opening.value) managing.value = !managing.value
}

function playInstallation(game, launcher) {
  showInstallations.value = false
  return open(launcher, game.direct ? game : launcher)
}

async function open(item, target = item) {
  if ((managing.value || !item.available) && canAdminister.value)
    return router.push({ name: 'admin-game-profiles', state: { launcherPreset: item.launcher } })
  if (!item.available || opening.value) return
  opening.value = item.guid
  const token = generation
  try {
    if (!(await resume(target.guid)) && generation === token)
      emit('play-item', {
        guid: target.guid,
        title: target.title,
        launcher: item.launcher,
        media_type: 'GAMES',
      })
  } finally {
    if (generation === token) opening.value = ''
  }
}

watch(canAdminister, () => {
  managing.value = false
})
watch(
  () => [props.mediaType, auth.user?.guid],
  () => load(),
  { immediate: true },
)
onMounted(() => document.addEventListener('visibilitychange', refresh))
onDeactivated(() => {
  active = false
})
onActivated(() => {
  if (active) return
  active = true
  refresh()
})
onBeforeUnmount(() => {
  generation++
  document.removeEventListener('visibilitychange', refresh)
})
</script>

<style lang="scss" scoped>
.launchers {
  container: stores / inline-size;
}
.library-button {
  margin-right: 8px;
}
.launcher-installations {
  width: min(94vw, 520px);
  max-height: min(78dvh, 680px);
  display: flex;
  flex-direction: column;
  .scroll {
    padding-block: 4px 12px;
  }
  .installation-icon {
    width: 32px;
    height: 32px;
  }
  .q-item__label {
    overflow-wrap: anywhere;
  }
}
.launcher-grid {
  display: grid;
  grid-auto-rows: 1fr;
  gap: 12px;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 188px), 1fr));
  @container stores (min-width: 1220px) and (max-width: 2539px) {
    grid-template-columns: repeat(7, minmax(0, 1fr));
  }
  @container stores (min-width: 2540px) {
    grid-template-columns: repeat(14, minmax(0, 1fr));
  }
  @container stores (max-width: 580px) {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
  }
}
.launcher-tile {
  --accent: 124 169 214;
  &[data-store='steam'] {
    --accent: 66 166 232;
  }
  &[data-store='battlenet'] {
    --accent: 0 124 255;
  }
  &[data-store='heroic'] {
    --accent: 71 194 176;
  }
  &[data-store='lutris'] {
    --accent: 245 156 32;
  }
  &[data-store='ea-app'] {
    --accent: 255 83 63;
  }
  &[data-store='ubisoft-connect'] {
    --accent: 116 111 255;
  }
  &[data-store='rockstar-games-launcher'] {
    --accent: 255 173 0;
  }
  &[data-store='epic-games-store'] {
    --accent: 179 188 208;
  }
  &[data-store='gog-galaxy'] {
    --accent: 174 108 250;
  }
  &[data-store='itchio'] {
    --accent: 249 98 105;
  }
  &[data-store='prismlauncher'] {
    --accent: 90 207 161;
  }
  position: relative;
  min-width: 0;
  min-height: 110px;
  padding: 14px;
  border: 1px solid rgb(var(--accent) / 22%);
  &.setup-tile {
    border-style: dashed;
    border-color: rgb(var(--accent) / 38%);
  }
  &:disabled {
    cursor: default;
    background: #17191d;
    .brand {
      opacity: 0.7;
    }
  }
  border-radius: 14px;
  background:
    radial-gradient(100% 120% at 0% 0%, rgb(var(--accent) / 30%), transparent 94%), #131518;
  color: #fff;
  cursor: pointer;
  text-align: left;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: flex-end;
  gap: 4px;
  .brand {
    width: 36px;
    height: 36px;
    font-size: 36px;
    margin-bottom: auto;
  }
  .action {
    position: absolute;
    top: 16px;
    right: 14px;
    opacity: 0.75;
  }
  strong {
    margin-top: 6px;
    font-size: 16px;
    line-height: 1.2;
    overflow-wrap: anywhere;
  }
  span {
    font-size: 13px;
    line-height: 1.3;
    color: #c2c7d0;
  }
  &:enabled:hover,
  &:focus-visible {
    outline: 2px solid rgb(var(--accent));
    outline-offset: 2px;
    .action {
      opacity: 1;
    }
  }
}
@container stores (max-width: 760px) {
  .launcher-grid .launcher-tile {
    min-height: 64px;
    padding: 10px;
    display: grid;
    grid-template-columns: 26px minmax(0, 1fr);
    grid-template-rows: auto auto;
    align-content: center;
    align-items: center;
    column-gap: 9px;
    row-gap: 3px;
    .brand {
      width: 26px;
      height: 26px;
      font-size: 26px;
      grid-row: span 2;
      margin: 0;
    }
    .action {
      display: none;
    }
    &[aria-busy='true'] {
      .brand {
        visibility: hidden;
      }
      .action {
        display: block;
        inset: 50% auto auto 13px;
        transform: translateY(-50%);
      }
    }
    strong {
      margin: 0;
      font-size: 14px;
      text-wrap: balance;
    }
    span {
      font-size: 12px;
    }
  }
}
@container stores (max-width: 350px) {
  .launcher-grid .launcher-tile {
    padding: 8px;
    column-gap: 6px;
    grid-template-columns: 22px minmax(0, 1fr);
    .brand {
      width: 22px;
      height: 22px;
      font-size: 22px;
    }
    strong {
      font-size: 13px;
    }
  }
  .library-button {
    margin-right: 2px;
  }
}
</style>
