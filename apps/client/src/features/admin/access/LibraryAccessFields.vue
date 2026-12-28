<template>
  <div class="library-rights">
    <AccountHours v-model="values.access_schedules" :busy="busy" />
    <div>
      <h3>{{ t('settings.parentalControl') }}</h3>
      <q-select
        v-model="values.parental_max_age"
        outlined
        dense
        :disable="busy"
        :label="t('settings.maximumAge')"
        :options="ages"
        :option-label="ageLabel"
        :display-value="ageLabel(values.parental_max_age)"
        stack-label
      />
      <p class="note">{{ t('settings.parentalControlDescription') }}</p>
      <p v-if="!server && serverAge != null" class="note">
        {{ t('access.ceilingAge', { age: ageLimitLabel(serverAge, t) }) }}
      </p>
    </div>
    <div v-for="section in sections" :key="section.name" class="rights-set">
      <h3>{{ t('access.' + section.name) }}</h3>
      <template v-for="key in section.keys" :key="key">
        <q-select
          v-if="!server"
          v-model="values[key]"
          outlined
          dense
          :label="label(key)"
          :options="states"
          map-options
          emit-value
          stack-label
          :display-value="states.find((s) => s.value === (values[key] ?? null)).label"
          :disable="disabled(key)"
          :data-right="key"
        />
        <q-toggle
          v-else
          :model-value="values[key] ?? PARTY_RIGHTS.includes(key)"
          :label="label(key)"
          :disable="disabled(key)"
          :data-right="key"
          @update:model-value="values[key] = $event"
        />
        <p v-if="serverLimits.includes(key)" class="note" :data-ceiling="key">
          {{ t('access.blockedServer') }}
        </p>
        <p v-else-if="key === 'game_launchers_enabled'" class="note">
          {{ t(launcherRestricted ? 'access.blockedLauncher' : 'launchers.grantHint') }}
        </p>
      </template>
      <p class="note" v-if="section.hint">{{ t('access.' + section.hint) }}</p>
    </div>
    <div>
      <h3>{{ t('access.perLibrary') }}</h3>
      <q-expansion-item
        v-for="library in libraries"
        :key="library.value"
        class="library-box"
        :label="library.label"
        :icon="icons[library.value]"
        :caption="summary(library.value)"
        :data-library="library.value"
        switch-toggle-side
      >
        <div class="library-body">
          <q-select
            :model-value="rule(library.value).show_restricted ?? null"
            :label="t('access.visibility')"
            outlined
            dense
            stack-label
            emit-value
            map-options
            :options="visibility"
            :disable="busy"
            class="multiline"
            :display-value="
              visibility.find((s) => s.value === (rule(library.value).show_restricted ?? null))
                ?.label || t('access.hidden')
            "
            @update:model-value="set(library.value, { show_restricted: $event })"
          />
          <template v-if="library.value === 'games'">
            <q-btn
              v-if="server"
              outline
              no-caps
              align="left"
              icon="mdi-controller-classic-outline"
              :label="t('access.serverPlatforms')"
              to="/admin/libraries/games?section=offerings"
            />
            <PlatformRules
              v-else
              :model-value="rule(library.value).platforms"
              :busy="busy"
              @update:model-value="set(library.value, { platforms: $event })"
            />
          </template>
          <q-toggle
            :model-value="rule(library.value).only_allowed === true"
            :label="t('access.listMode')"
            :disable="busy"
            @update:model-value="set(library.value, { only_allowed: $event })"
          />
          <TitleRules
            :library="library.value"
            :rule="rule(library.value)"
            :busy="busy"
            @change="set(library.value, $event)"
          />
          <q-separator />
          <LibraryTimes
            :individual="individual"
            :busy="busy"
            :model-value="rule(library.value).time"
            @update:model-value="set(library.value, { time: $event })"
          />
        </div>
      </q-expansion-item>
    </div>
  </div>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { ageLimitLabel } from 'src/shared/utils/userDisplay'
import { buildLibraryOptions, REQUEST_RIGHTS, PARTY_RIGHTS } from './userEditOptions'
import AccountHours from './AccountHours.vue'
import TitleRules from './TitleRules.vue'
import PlatformRules from './PlatformRules.vue'
import LibraryTimes from './LibraryTimes.vue'
const props = defineProps({
  individual: Boolean,
  busy: Boolean,
  server: Boolean,
  restrictedLaunchers: Boolean,
  serverAge: Number,
  serverLimits: { type: Array, default: () => [] },
})
const values = defineModel({ type: Object, required: true })
const { t } = useI18n()
const ages = [null, ...Array.from({ length: 22 }, (_, i) => i)]
const ageLabel = (age) => (!props.server && age == null ? inherit.value : ageLimitLabel(age, t))
const libraries = computed(() => buildLibraryOptions(t))
const inherit = computed(() => t(props.individual ? 'access.inherited' : 'access.inheritServer'))
const label = (key) =>
  t(
    { game_launchers_enabled: 'launchers.allow', remote_access_enabled: 'access.remote' }[key] ||
      'access.' + key,
  )
const launcherRestricted = computed(() => {
  const games = rule('games')
  return (
    props.restrictedLaunchers ||
    values.value.parental_max_age != null ||
    games.only_allowed ||
    !!games.block?.length ||
    (games.platforms != null && !games.platforms.includes('pc'))
  )
})
const sections = [
  { name: 'otherRights', keys: ['remote_access_enabled', 'game_launchers_enabled'] },
  { name: 'requests', keys: REQUEST_RIGHTS, hint: 'requestNote' },
  { name: 'party', keys: PARTY_RIGHTS, hint: 'partyNote' },
]
const states = computed(() => [
  { value: null, label: inherit.value },
  { value: true, label: t('common.enabled') },
  { value: false, label: t('common.disabled') },
])
const visibility = computed(() => [
  { value: null, label: props.server ? t('access.chooseVisibility') : inherit.value },
  { value: false, label: t('access.hidden') },
  { value: true, label: t('access.visible') },
])
const icons = {
  movies: 'mdi-movie-outline',
  series: 'mdi-television',
  games: 'mdi-gamepad-variant-outline',
  books: 'mdi-book-open-variant',
  music: 'mdi-music-note-outline',
}
const disabled = (key) =>
  props.busy ||
  (key === 'game_launchers_enabled' && launcherRestricted.value && values.value[key] !== true) ||
  (key !== 'party_join' && PARTY_RIGHTS.includes(key) && values.value.party_join === false)
function rule(key) {
  return values.value.library_rules?.[key] || {}
}
function set(key, piece) {
  const rules = { ...values.value.library_rules }
  const updated = { ...rule(key), ...piece }
  if (
    updated.block?.length ||
    updated.allow?.length ||
    updated.only_allowed ||
    updated.platforms != null ||
    updated.time ||
    updated.show_restricted != null
  )
    rules[key] = updated
  else delete rules[key]
  values.value.library_rules = Object.keys(rules).length ? rules : null
}
function summary(key) {
  const item = rule(key)
  const parts = []
  if (item.allow?.length || item.block?.length)
    parts.push(
      t('access.listCount', { allow: item.allow?.length || 0, block: item.block?.length || 0 }),
    )
  else if (item.only_allowed) parts.push(t('access.listMode'))
  if (item.platforms != null)
    parts.push(t('access.platformCount', { count: item.platforms.length }))
  if (item.time)
    parts.push(
      t(item.time.windows?.length || item.time.budgets?.length ? 'access.time' : 'access.noTime'),
    )
  if (item.show_restricted != null)
    parts.push(t(item.show_restricted ? 'access.visible' : 'access.hidden'))
  return parts.join(' · ') || (props.server ? t('access.everyone') : inherit.value)
}
</script>
<style scoped lang="scss">
.library-rights,
.rights-set,
.library-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 14px;
}
.library-rights {
  gap: 24px;
}
h3 {
  margin: 0 0 10px;
  font-size: 15px;
  line-height: 1.4;
  font-weight: 560;
}
.rights-set {
  gap: 10px;
}
.rights-set h3 {
  margin-bottom: 0;
}
.note {
  font-size: 12px;
  line-height: 1.5;
  color: #abb5c0;
  margin: 6px 0 0;
}
.library-box {
  border: 1px solid #ffffff20;
  border-radius: 12px;
  overflow: hidden;
  margin-top: 8px;
}
.library-body {
  padding: 10px 14px 16px;
}
:deep(.multiline .q-field__label) {
  text-overflow: ellipsis;
  max-width: 125%;
}
</style>
