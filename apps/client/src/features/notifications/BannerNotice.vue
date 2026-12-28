<template>
  <q-banner
    :class="[
      'bg-' + getTypeColor(banner.banner_type),
      banner.banner_type === 'warning' ? 'text-grey-10' : 'text-white',
    ]"
    inline-actions
  >
    <template v-slot:avatar>
      <q-icon :name="getBannerIcon(banner.banner_type)" size="md" />
    </template>

    <div class="banner-content">
      <div class="text-weight-bold q-mb-xs">{{ banner.title }}</div>
      <div class="text-body2">
        <template v-for="(part, index) in linkifyParts(banner.message)" :key="index">
          <a
            v-if="part.href"
            :href="part.href"
            target="_blank"
            rel="noopener noreferrer"
            class="banner-link"
          >
            {{ part.text }}
          </a>
          <template v-else>{{ part.text }}</template>
        </template>
      </div>
    </div>

    <template v-slot:action>
      <q-btn
        v-if="banner.dismissible && !preview"
        flat
        round
        dense
        icon="mdi-close"
        :aria-label="$t('common.close')"
        @click="$emit('dismiss')"
      />
    </template>
  </q-banner>
</template>
<script setup>
import { getTypeColor, getBannerIcon } from './banner'
defineProps({ banner: { type: Object, required: true }, preview: Boolean })
defineEmits(['dismiss'])

const URL_PATTERN = /(https?:\/\/[^\s]+)/g

const linkifyParts = (text = '') => {
  const message = String(text ?? '')
  const parts = []
  let lastIndex = 0

  for (const match of message.matchAll(URL_PATTERN)) {
    const url = match[0]
    const index = match.index ?? 0

    if (index > lastIndex) {
      parts.push({ text: message.slice(lastIndex, index) })
    }

    parts.push({ text: url, href: url })
    lastIndex = index + url.length
  }

  if (lastIndex < message.length) {
    parts.push({ text: message.slice(lastIndex) })
  }

  return parts.length ? parts : [{ text: message }]
}
</script>
<style scoped>
.banner-content {
  flex: 1;
  overflow-wrap: anywhere;
}

.banner-link {
  color: inherit;
  font-weight: bold;
  text-decoration: underline;
}
</style>
