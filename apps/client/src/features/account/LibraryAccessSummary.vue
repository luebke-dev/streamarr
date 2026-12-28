<template>
  <div class="rights-view">
    <dl class="facts">
      <div v-if="effective.group_names?.length">
        <dt>{{ t('editUser.groups') }}</dt>
        <dd>{{ effective.group_names.join(', ') }}</dd>
      </div>
      <div class="age-rule">
        <dt>{{ t(personal ? 'settings.parentalControl' : 'settings.maximumAge') }}</dt>
        <dd>
          <q-badge color="grey-9">{{ ageLimitLabel(effective.parental_max_age, t) }}</q-badge>
        </dd>
        <small v-for="source in effective.age_sources" :key="source.group">
          {{ sourceLabel(source)
          }}<template v-if="effective.age_sources.length > 1">
            · {{ ageLimitLabel(source.age, t) }}</template
          >
        </small>
      </div>
      <div v-if="effective.access_schedules?.length || effective.access_schedule_active === false">
        <dt>{{ t('access.hours') }}</dt>
        <dd v-if="!effective.access_schedules?.length">{{ t('access.hoursConflict') }}</dd>
        <dd v-for="(w, i) in effective.access_schedules" :key="i">
          {{ days[loginDays.indexOf(w.day_of_week)]?.label }} · {{ hour(w.start_hour) }}–{{
            hour(w.end_hour)
          }}
        </dd>
      </div>
      <div>
        <dt>{{ t('adminGroups.allowedLibraries') }}</dt>
        <dd>
          {{
            libraries
              .filter((l) => permitted(l.value))
              .map((l) => l.label)
              .join(', ') || t('editUser.noLibraries')
          }}
        </dd>
        <small v-if="effective.source">{{ t('editUser.sources.' + effective.source) }}</small>
      </div>
    </dl>
    <p v-if="personal && effective.source !== 'superuser'" class="text-caption text-grey-5 q-mb-sm">
      {{ t('settings.ageManaged') }}
      <template v-if="effective.parental_max_age != null">{{
        t('settings.parentalControlDescription')
      }}</template>
    </p>
    <p v-if="effective.source === 'superuser'" class="text-caption text-grey-5">
      {{ t('access.adminSettings') }}
    </p>
    <template v-else>
      <q-expansion-item
        v-for="lib in libraries"
        :key="lib.value"
        dense
        class="section"
        :label="lib.label"
        :icon="allowed(lib.value) ? 'mdi-check-circle-outline' : 'mdi-lock-outline'"
        :caption="summary(lib.value)"
        :data-policy="lib.value"
        :disable="!permitted(lib.value)"
      >
        <div class="section-body">
          <div v-if="lib.value === 'games'" class="rule">
            <strong>{{ t('adminLibrary.allowedPlatforms') }}</strong>
            <small>{{ games }}</small>
          </div>
          <div v-for="(budget, i) in time(lib.value)?.budgets" :key="i">
            <div class="row justify-between items-center q-col-gutter-xs">
              <strong>{{
                budget.period === 'rolling'
                  ? t('access.periodLength', { time: duration(60 * budget.period_minutes) })
                  : t('access.' + budget.period)
              }}</strong>
              <span>{{
                t('access.left', {
                  time: duration(budget.remaining_seconds),
                  total: duration(60 * budget.minutes),
                })
              }}</span>
            </div>
            <q-linear-progress
              rounded
              class="q-mt-xs"
              size="5px"
              :value="budget.remaining_seconds / (60 * budget.minutes)"
              color="primary"
            />
            <small v-if="budget.resets_at">{{
              t('access.resetAt', { time: date(budget.resets_at) })
            }}</small>
          </div>
          <strong v-if="time(lib.value)?.extra_seconds"
            >{{ t('access.extra', { time: duration(time(lib.value).extra_seconds) }) }} ·
            {{ t('access.grantValid', { time: date(time(lib.value).extra_until) }) }}</strong
          >
          <strong v-if="time(lib.value)?.window_until">{{
            t('access.through', { time: date(time(lib.value).window_until) })
          }}</strong>
          <template v-if="rules(lib.value)?.sources?.length">
            <div v-for="source in rules(lib.value).sources" :key="sourceLabel(source)" class="rule">
              <strong>{{ sourceLabel(source) }}</strong>
              <small v-if="source.platform_count != null">{{
                t('access.platformCount', { count: source.platform_count })
              }}</small>
              <small v-if="source.time_overridden">{{ t('access.inheritedTime') }}</small>
              <small v-if="source.only_allowed">{{ t('access.listMode') }}</small>
              <small v-if="source.allow_count || source.block_count">{{
                t('access.listCount', { allow: source.allow_count, block: source.block_count })
              }}</small>
              <small v-if="source.time?.windows?.length || source.time?.budgets?.length">{{
                source.time.timezone
              }}</small>
              <small v-for="(w, i) in source.time?.windows" :key="i"
                >{{ w.days.map((day) => days[day].label).join(', ') }} · {{ w.start }}–{{
                  w.end
                }}</small
              >
              <small v-for="(b, i) in source.time?.budgets" :key="'b' + i"
                >{{
                  b.period === 'rolling'
                    ? t('access.periodLength', { time: duration(60 * b.period_minutes) })
                    : t('access.' + b.period)
                }}
                · {{ duration(60 * b.minutes) }}</small
              >
              <small
                v-if="source.time && !source.time.windows?.length && !source.time.budgets?.length"
                >{{ t('access.noTime') }}</small
              >
            </div>
            <small
              >{{ t('access.visibility') }} ·
              {{ t(rules(lib.value).show_restricted ? 'access.visible' : 'access.hidden') }}</small
            >
          </template>
          <small v-else>{{ t('access.everyone') }}</small>
          <small v-if="time(lib.value)?.server_limits?.length">{{ t('access.ceilingTime') }}</small>
          <template v-if="personal">
            <q-btn
              v-for="reason in requestable(lib.value)"
              :key="reason"
              no-caps
              outline
              color="primary"
              :disable="time(lib.value).pending?.includes(reason) || !!busy"
              :loading="busy === reason"
              :label="
                t(time(lib.value).pending?.includes(reason) ? 'access.pending' : 'access.' + reason)
              "
              @click="request(lib.value, reason)"
            />
          </template>
        </div>
      </q-expansion-item>
    </template>
    <q-expansion-item
      class="section"
      dense
      icon="mdi-shield-account-outline"
      :label="t('access.rights')"
    >
      <div class="section-body">
        <div v-for="key in rightKeys" :key="key" class="row no-wrap items-start">
          <q-icon
            class="q-mr-sm"
            size="18px"
            :color="effective[key] ? 'positive' : 'grey-6'"
            :name="effective[key] ? 'mdi-check-circle-outline' : 'mdi-cancel'"
            :aria-label="t(effective[key] ? 'common.enabled' : 'common.disabled')"
          />
          <div>
            {{ t(labels[key] || 'access.' + key) }}
            <small
              v-if="
                effective.server_limits?.includes(key) ||
                Object.hasOwn(effective.right_sources || {}, key) ||
                ((PARTY_RIGHTS.includes(key) || REQUEST_RIGHTS.includes(key)) &&
                  effective.right_sources)
              "
              >{{ origin(key) }}</small
            >
          </div>
        </div>
      </div>
    </q-expansion-item>
    <q-expansion-item
      class="section"
      dense
      icon="mdi-tune"
      :label="t('adminGroups.streamingLimits')"
    >
      <dl class="facts section-body">
        <div v-for="[key, label] in STREAM_LIMITS" :key="key">
          <dt>{{ t('adminGroups.' + label) }}</dt>
          <dd>{{ effective[key] }}</dd>
        </div>
        <div v-for="quality in qualities" :key="quality.key">
          <dt>{{ quality.label }}</dt>
          <dd>
            {{
              quality.options.find((o) => o.value === effective[quality.key])?.label ??
              t('access.unlimited')
            }}
          </dd>
        </div>
        <div v-for="[name, label] in RATE_LIMITS" :key="name">
          <dt>{{ t('adminGroups.' + label) }}</dt>
          <dd>{{ limit(name) }}</dd>
        </div>
      </dl>
    </q-expansion-item>
  </div>
</template>
<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuasar } from 'quasar'
import { ageLimitLabel } from 'src/shared/utils/userDisplay'
import {
  remainingTime,
  dayOptions,
  localDate,
  loginDays,
  hour,
} from 'src/shared/utils/libraryAccess'
import {
  buildAudioQualityOptions,
  buildLibraryOptions,
  VIDEO_QUALITY_OPTIONS,
  STREAM_LIMITS,
  RATE_LIMITS,
  REQUEST_RIGHTS,
  PARTY_RIGHTS,
} from 'src/features/admin/access/userEditOptions'
import { askForTime } from 'src/features/acquisition/usePlaybackAccess'
const props = defineProps({ effective: { type: Object, required: true }, personal: Boolean })
const emit = defineEmits(['refresh'])
const { t, locale } = useI18n()
const q = useQuasar()
const busy = ref('')
const labels = {
  game_launchers_enabled: 'launchers.title',
  mcp_enabled: 'mcp.title',
  favorites_permanent: 'adminGroups.favoritesPermanent',
  remote_access_enabled: 'access.remote',
}
const rightKeys = computed(() => [
  ...PARTY_RIGHTS,
  ...(props.effective.source === 'superuser' ? [] : REQUEST_RIGHTS),
  ...Object.keys(labels),
])
const days = computed(() => dayOptions(locale.value))
const libraries = computed(() => buildLibraryOptions(t))
const time = (key) => props.effective.library_time?.[key]
const rules = (key) => props.effective.library_controls?.[key]
const permitted = (key) => props.effective.allowed_libraries?.includes(key)
const noGames = computed(
  () =>
    props.effective.game_platforms != null && !Object.keys(props.effective.game_platforms).length,
)
const games = computed(() => {
  if (props.effective.game_platforms == null) return t('adminLibrary.allPlatforms')
  return Object.values(props.effective.game_platforms).join(', ') || t('access.noPlatforms')
})
const allowed = (key) =>
  permitted(key) && time(key)?.allowed !== false && !(key === 'games' && noGames.value)
const duration = (value) => remainingTime(value, locale.value)
const date = (value) => localDate(value, locale.value)
const sourceLabel = (source) =>
  source.server ? t('access.server') : source.group || t('access.byUser')
function origin(key) {
  if (props.effective.server_limits?.includes(key)) return t('access.server')
  const sources = props.effective.right_sources?.[key]
  if (!sources) return t('access.byUser')
  return sources.length ? sources.join(', ') : t('access.defaultSource')
}
const qualities = computed(() => [
  {
    key: 'max_video_quality',
    label: t('adminGroups.maxVideoQuality'),
    options: VIDEO_QUALITY_OPTIONS,
  },
  {
    key: 'max_audio_quality',
    label: t('adminGroups.maxAudioQuality'),
    options: buildAudioQualityOptions(t),
  },
])
function limit(name) {
  const count = props.effective[name + '_limit']
  if (count == null) return t('access.unlimited')
  const more = props.effective.additional_rate_limits?.[name] ?? []
  return [[count, props.effective[name + '_period_minutes']], ...more]
    .map(([total, minutes]) => total + ' / ' + duration(60 * minutes))
    .join(' · ')
}
function summary(key) {
  if (!permitted(key)) return t('access.denied')
  if (key === 'games' && noGames.value) return t('access.noPlatforms')
  const status = time(key)
  if (status?.reason)
    return t(status.reason === 'outside_hours' ? 'access.windowClosed' : 'access.timeUsed')
  if (status?.remaining_seconds != null)
    return t('access.used', { time: duration(status.remaining_seconds) })
  return rules(key)?.sources?.some((row) => row.only_allowed)
    ? t('access.listMode')
    : t('access.allowed')
}
function requestable(key) {
  const status = time(key)
  if (!status) return []
  return [
    ...(props.effective.request_time &&
    !status.server_limits?.includes('budget_exhausted') &&
    status.budget_remaining_seconds != null &&
    status.budget_remaining_seconds <= 300
      ? ['budget_exhausted']
      : []),
    ...(props.effective.request_outside_hours &&
    !status.server_limits?.includes('outside_hours') &&
    status.window_remaining_seconds != null &&
    status.window_remaining_seconds <= 300
      ? ['outside_hours']
      : []),
  ]
}
async function request(key, reason) {
  if (busy.value) return
  busy.value = reason
  try {
    await askForTime(key, reason)
    q.notify({ type: 'positive', message: t('access.sent') })
  } catch {
    q.notify({ type: 'warning', message: t('common.actionFailed') })
  } finally {
    emit('refresh')
    busy.value = ''
  }
}
</script>
<style scoped>
.rights-view {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 8px;
  line-height: 1.45;
  overflow-wrap: anywhere;
}
.facts {
  display: grid;
  gap: 12px;
  grid-template-columns: repeat(auto-fit, minmax(min(150px, 100%), 1fr));
  margin: 6px 0 12px;
}
.facts dt,
small {
  font-size: 12px;
  color: #aab1bb;
  display: block;
}
.facts dd {
  margin: 2px 0 0;
  font-weight: 550;
}
.section {
  border: 1px solid #ffffff1a;
  border-radius: 12px;
  overflow: hidden;
  padding: 5px 0;
}
.section-body {
  padding: 10px 14px;
  display: grid;
  gap: 12px;
}
.rule {
  border-left: 2px solid var(--q-primary);
  padding-left: 10px;
}
.section :deep(.q-item__section--avatar) {
  min-width: 30px;
}
</style>
