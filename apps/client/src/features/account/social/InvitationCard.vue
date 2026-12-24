<template>
  <ServiceCard
    :label="row.label"
    icon="mdi-link-variant"
    :host="row.reference"
    @edit="emit('edit')"
    @remove="emit('remove')"
  >
    <template #caption>
      <q-item-label v-if="admin" caption class="invite-status text-grey-4"
        >{{ t('adminInvites.colCreatedBy') }} · {{ row.creator }}</q-item-label
      >
      <q-item-label caption class="invite-status" :class="row.color">
        {{ !row.recipient ? row.status : row.status + ' · ' + row.recipient }}
      </q-item-label>
    </template>
    <template v-if="admin" #menu>
      <q-item v-if="row.available" clickable @click="copyInviteLink(row.invite)">
        <q-item-section avatar><q-icon name="mdi-content-copy" /></q-item-section>
        <q-item-section>{{ t('invite.copyLink') }}</q-item-section>
      </q-item>
    </template>
    <template v-else #actions>
      <q-item-section side>
        <div class="row no-wrap">
          <q-btn
            v-if="row.available"
            round
            flat
            icon="mdi-content-copy"
            :aria-label="t('invite.copyLink') + ' · ' + row.reference"
            @click="copyInviteLink(row.invite)"
          >
            <q-tooltip>{{ t('invite.copyLink') }}</q-tooltip>
          </q-btn>
          <q-btn
            round
            flat
            icon="mdi-trash-can-outline"
            color="red-4"
            :aria-label="t('invite.delete') + ' · ' + row.reference"
            @click="emit('remove')"
          >
            <q-tooltip>{{ t('invite.delete') }}</q-tooltip>
          </q-btn>
        </div>
      </q-item-section>
    </template>
    <ServiceMetrics class="invitation-info" :items="row.metrics" />
  </ServiceCard>
</template>
<script setup>
import { useI18n } from 'vue-i18n'
import { useInviteLink } from 'src/features/account/social/useInviteLink'
import ServiceCard from 'src/shared/components/lists/EntryCard.vue'
import ServiceMetrics from 'src/shared/components/lists/EntryMetrics.vue'

defineProps({ row: { type: Object, required: true }, admin: Boolean })
const emit = defineEmits(['edit', 'remove'])
const { t } = useI18n()
const copyInviteLink = useInviteLink()
</script>
<style scoped lang="scss">
.invite-status {
  overflow-wrap: anywhere;
}
.invitation-info {
  margin: 0 var(--inset) var(--inset);
  :deep(dd) {
    font-size: clamp(12px, 3.8cqi, 15px);
    overflow-wrap: anywhere;
  }
}
</style>
