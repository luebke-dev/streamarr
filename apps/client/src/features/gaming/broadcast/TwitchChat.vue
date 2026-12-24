<template>
  <aside v-if="lines.length || notice" class="twitch-chat" :aria-label="t('twitch.privateChat')">
    <strong><q-icon name="mdi-broadcast" /> #{{ channel }}</strong>
    <div v-if="notice && !lines.length">{{ t('twitch.' + notice) }}</div>
    <div v-for="line in lines" :key="line.id" class="message" dir="auto">
      <bdi>{{ line.name }}</bdi> {{ line.text }}
    </div>
  </aside>
</template>
<script setup>
import { computed, ref, onMounted, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { twitchChannel } from 'src/features/gaming/sessions/coordinatorService'
import { twitchChatSeconds } from 'src/features/gaming/sessions/gamePreferences'
import { listenToChat, chatLines } from 'src/features/gaming/broadcast/twitchChat'
const emit = defineEmits(['snapshot'])
const props = defineProps({
  relay: Boolean,
  channel: { type: String, required: true },
  userId: String,
})
const lifetime = twitchChatSeconds(props.userId) * 1000
const { t } = useI18n()
const lines = ref([])
const messages = computed(() => lines.value.map(({ name, text, received }) => ({
  name, text, expiresAt: received + lifetime,
})))
defineExpose({ messages })
const notice = ref('joining')
let disconnect, expiryTimer, noticeTimer
function expire() {
  clearTimeout(expiryTimer)
  const now = Date.now()
  lines.value = lines.value.filter((line) => line.received + lifetime > now)
  if (lines.value.length) {
    expiryTimer = setTimeout(expire, lines.value[0].received + lifetime - now)
  }
}
function showNotice(state) {
  clearTimeout(noticeTimer)
  notice.value = state
  noticeTimer = setTimeout(() => {
    notice.value = ''
  }, 2000)
}
onMounted(() => {
  showNotice('joining')
  document.addEventListener('visibilitychange', expire)
  if (props.relay) {
    let closed = false
    let timer
    async function poll() {
      try {
        const snapshot = await twitchChannel()
        if (closed) return
        emit('snapshot', snapshot)
        const { chat } = snapshot
        notice.value = ''
        lines.value = (chat || [])
          .map((m) => ({
            id: m.platform + m.id,
            name: m.platform + ' · ' + m.name,
            text: m.text,
            received: Date.now() - m.age * 1000,
          }))
          .slice(-5)
        expire()
      } catch {
        if (!closed) showNotice('retry')
      }
      if (!closed) timer = setTimeout(poll, 2000)
    }
    void poll()
    disconnect = () => {
      closed = true
      clearTimeout(timer)
    }
    return
  }
  disconnect = listenToChat(
    props.channel,
    (line) => {
      const updated = chatLines(lines.value, line, props.channel)
      if (updated === lines.value) return
      notice.value = ''
      lines.value = updated
      expire()
    },
    (value) => {
      if (value !== 'waiting' || notice.value === 'joining' || notice.value === 'retry')
        showNotice(value)
    },
  )
})
onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', expire)
  clearTimeout(expiryTimer)
  clearTimeout(noticeTimer)
  disconnect?.()
})
</script>
<style scoped>
.twitch-chat {
  position: absolute;
  left: max(14px, env(safe-area-inset-left));
  top: 28%;
  z-index: 4;
  width: min(320px, 36%);
  max-height: 36%;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  justify-content: flex-end;
  pointer-events: none;
  user-select: none;
  padding: 7px 10px;
  color: white;
  font-size: clamp(12px, 1.6cqw, 15px);
  line-height: 1.35;
  background: linear-gradient(100deg, #090e1dd9, #090e1d85);
  border-left: 3px solid #ac84ff;
  border-radius: 6px 12px 12px 6px;
  text-shadow: 0 1px 3px black;
  overflow-wrap: anywhere;
}
strong,
bdi {
  color: #dec8ff;
  font-weight: 700;
}
.message {
  flex: none;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
</style>
