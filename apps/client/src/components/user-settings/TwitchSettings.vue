<template>
  <q-expansion-item
    icon="mdi-broadcast"
    :label="account.relay ? 'ContentCreatorr' : 'Twitch'"
    class="rounded-borders q-mb-md"
    :caption="account.login || (account.configured ? t('twitch.saved') : t('twitch.setup'))"
  >
    <div class="q-pa-md">
      <div v-if="account.relay">
        <p>{{ t('twitch.relayInfo') }}</p>
        <q-toggle
          v-model="options.facecamCutout"
          :label="t('twitch.cutout')"
          @update:model-value="saveTwitchOptions(auth.user?.guid, options)"
        />
        <p class="text-caption">{{ t('twitch.cutoutHint') }}</p>
        <q-btn
          v-if="account.studio_url"
          flat
          no-caps
          icon="mdi-open-in-new"
          :label="t('twitch.openStudio')"
          @click="openExternalUrl(account.studio_url)"
        />
      </div>
      <template v-else>
        <p>{{ t('twitch.info') }}</p>
        <q-expansion-item
          v-if="auth.isAdmin"
          icon="mdi-cog-outline"
          :label="t('twitch.app')"
          class="q-mb-sm"
        >
          <p>{{ t('twitch.appHelp') }}</p>
          <q-input v-model.trim="clientId" dense outlined :label="t('twitch.app')" maxlength="64" />
          <q-btn
            flat
            no-caps
            :label="t('twitch.register')"
            @click="openExternalUrl('https://dev.twitch.tv/console/apps/create')"
          />
          <q-btn
            no-caps
            color="primary"
            :label="t('twitch.saveApp')"
            :disable="
              busy ||
              !!pending ||
              clientId === account.client_id ||
              !/^[a-zA-Z0-9]{10,64}$/.test(clientId)
            "
            @click="run(() => twitchApp(clientId))"
          />
        </q-expansion-item>
        <template v-if="pending">
          <p>{{ t('twitch.confirm') }}</p>
          <div class="text-h5 q-my-sm">{{ pending.code }}</div>
          <q-btn
            no-caps
            color="deep-purple-7"
            :label="t('twitch.activate')"
            @click="
              openExternalUrl(
                'https://www.twitch.tv/activate?public=true&amp;device-code=' +
                  encodeURIComponent(pending.code),
              )
            "
          />
          <q-btn flat no-caps :label="t('twitch.cancel')" @click="cancel" />
        </template>
        <template v-else-if="account.linked">
          <div class="text-subtitle1">#{{ account.login }}</div>
          <q-toggle
            class="full-width"
            :disable="busy"
            :model-value="account.automatic"
            :label="t('twitch.autoTitle')"
            @update:model-value="(value) => run(() => twitchAutomation(value, account.tags))"
          />
          <q-toggle
            class="full-width"
            :disable="busy"
            :model-value="account.tags"
            :label="t('twitch.autoTags')"
            @update:model-value="(value) => run(() => twitchAutomation(account.automatic, value))"
          />
        </template>
        <q-btn
          v-else-if="account.client_id"
          no-caps
          icon="mdi-broadcast"
          color="deep-purple-7"
          :loading="busy"
          :label="t('twitch.connect')"
          @click="begin"
        />
        <p v-else-if="!auth.isAdmin">{{ t('twitch.needsAdmin') }}</p>
        <q-form v-if="!account.configured && !pending" class="q-mt-md" @submit="saveKey">
          <p>{{ t('twitch.manual') }}</p>
          <q-input
            v-model="key"
            type="password"
            autocomplete="new-password"
            autocapitalize="off"
            :spellcheck="false"
            outlined
            dense
            maxlength="256"
            :label="t('twitch.key')"
          />
          <q-btn
            class="q-mt-sm"
            color="primary"
            no-caps
            type="submit"
            :disable="!key.trim() || account.configured == null"
            :loading="busy"
            :label="t('twitch.save')"
          />
        </q-form>
      </template>
      <div v-if="account.configured && !pending" class="q-mt-md">
        <q-toggle
          class="full-width"
          v-model="options.autoChat"
          :label="
            t('twitch.autoChat').replaceAll('Twitch', account.relay ? 'ContentCreatorr' : 'Twitch')
          "
          @update:model-value="saveTwitchOptions(auth.user?.guid, options)"
        />
        <div class="q-mt-sm q-mb-xs">
          {{
            t('twitch.startMode').replaceAll('Twitch', account.relay ? 'ContentCreatorr' : 'Twitch')
          }}
        </div>
        <q-btn-toggle
          v-model="options.startMode"
          :aria-label="
            t('twitch.startMode').replaceAll('Twitch', account.relay ? 'ContentCreatorr' : 'Twitch')
          "
          spread
          no-caps
          unelevated
          toggle-color="deep-purple-7"
          :options="['yes', 'no', 'ask'].map((value) => ({ value, label: t('twitch.' + value) }))"
          @update:model-value="saveTwitchOptions(auth.user?.guid, options)"
        />
        <p v-if="options.startMode === 'yes'" class="text-caption q-mt-xs">
          {{ t(account.relay ? 'twitch.relayInfo' : 'twitch.publicHint') }}
        </p>
        <div class="q-mt-sm q-mb-xs">
          {{
            t('twitch.leaveMode').replaceAll('Twitch', account.relay ? 'ContentCreatorr' : 'Twitch')
          }}
        </div>
        <q-select
          v-model="options.leaveMode"
          dense
          outlined
          emit-value
          map-options
          :aria-label="
            t('twitch.leaveMode').replaceAll('Twitch', account.relay ? 'ContentCreatorr' : 'Twitch')
          "
          :options="
            ['ask', 'keep', 'stop'].map((value) => ({
              value,
              label: t('twitch.' + (value === 'stop' ? 'stopOnly' : value)).replaceAll(
                'Twitch',
                account.relay ? 'ContentCreatorr' : 'Twitch',
              ),
            }))
          "
          @update:model-value="saveTwitchOptions(auth.user?.guid, options)"
        />
        <div class="row justify-between q-mt-sm">
          <span>{{ t('twitch.duration') }}</span>
          <strong>{{ seconds }} s</strong>
        </div>
        <q-slider
          v-model="seconds"
          :aria-label="t('twitch.duration')"
          :min="3"
          :max="30"
          :step="1"
          label
          :label-value="seconds + ' s'"
          @change="saveTwitchChatSeconds(auth.user?.guid, $event)"
        />
      </div>
      <q-btn
        v-if="account.configured && !account.relay && !pending"
        flat
        color="negative"
        no-caps
        :loading="busy"
        :label="t(account.linked ? 'twitch.disconnect' : 'twitch.remove')"
        @click="run(() => setTwitchKey(''))"
      />
      <div v-if="failed" role="alert" class="text-negative q-mt-sm">
        {{ t(account.relay ? 'twitch.relayError' : 'twitch.error') }}
      </div>
    </div>
  </q-expansion-item>
  <q-expansion-item
    v-if="!isDesktopApp()"
    icon="mdi-timer-outline"
    :label="t('twitch.idleSettings')"
    class="rounded-borders q-mb-md"
  >
    <div class="q-pa-md">
      <p class="text-caption">
        {{
          t('twitch.idleHint').replaceAll('Twitch', account.relay ? 'ContentCreatorr' : 'Twitch')
        }}
      </p>
      <div
        v-for="field in account.configured ? ['gameMinutes', 'twitchMinutes'] : ['gameMinutes']"
        :key="field"
      >
        <div class="row justify-between">
          <span>{{
            t('twitch.' + field).replaceAll('Twitch', account.relay ? 'ContentCreatorr' : 'Twitch')
          }}</span>
          <strong>{{ options[field] }} min</strong>
        </div>
        <q-slider
          v-model="options[field]"
          :aria-label="
            t('twitch.' + field).replaceAll('Twitch', account.relay ? 'ContentCreatorr' : 'Twitch')
          "
          :min="1"
          :max="field === 'gameMinutes' ? 60 : options.gameMinutes"
          :step="1"
          label
          :disable="field === 'twitchMinutes' && options.gameMinutes === 1"
          @update:model-value="
            options.twitchMinutes = Math.min(options.gameMinutes, options.twitchMinutes)
          "
          @change="saveTwitchOptions(auth.user?.guid, options)"
        />
      </div>
    </div>
  </q-expansion-item>
</template>
<script setup>
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  twitchOptions,
  saveTwitchOptions,
  twitchChatSeconds,
  saveTwitchChatSeconds,
} from 'src/utils/gamePreferences'
import { useAuthStore } from 'src/stores/auth'
import { openExternalUrl, isDesktopApp } from 'src/utils/desktopPlatform'
import {
  twitchAccount,
  twitchConnect,
  twitchActivate,
  twitchApp,
  twitchAutomation,
  setTwitchKey,
} from 'src/services/lightraysService'
const auth = useAuthStore()
const options = ref(twitchOptions(auth.user?.guid))
const seconds = ref(twitchChatSeconds(auth.user?.guid))
const { t } = useI18n()
const account = ref({})
const clientId = ref('')
const busy = ref(false)
const failed = ref(false)
const key = ref('')
const pending = ref(null)
let timer,
  disposed = false
async function run(action) {
  if (busy.value) return
  busy.value = true
  failed.value = false
  try {
    await action?.()
    account.value = await twitchAccount()
    clientId.value = account.value.client_id || ''
  } catch {
    failed.value = true
  } finally {
    busy.value = false
  }
}
function saveKey() {
  const value = key.value.trim()
  if (!value) return
  key.value = ''
  return run(() => setTwitchKey(value))
}
function cancel() {
  clearTimeout(timer)
  pending.value = null
}
async function begin() {
  if (busy.value) return
  busy.value = true
  failed.value = false
  try {
    const flow = await twitchConnect()
    if (disposed) return
    pending.value = flow
    const until = Date.now() + flow.expires * 1000
    async function poll() {
      if (pending.value?.flow !== flow.flow) return
      try {
        if (Date.now() > until) throw new Error('expired')
        const result = await twitchActivate(flow.flow)
        if (disposed) return
        if (result.linked) {
          cancel()
          await run()
          return
        }
        if (pending.value) timer = setTimeout(poll, flow.interval * 1000)
      } catch {
        cancel()
        failed.value = true
      }
    }
    timer = setTimeout(poll, flow.interval * 1000)
  } catch {
    failed.value = true
  } finally {
    busy.value = false
  }
}
onMounted(() => run())
onBeforeUnmount(() => {
  disposed = true
  cancel()
})
</script>
