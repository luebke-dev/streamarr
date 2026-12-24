<template>
  <div class="admin-card account-head">
    <UserAvatar :user="user" size="48px" />
    <div class="identity">
      <strong>{{ name }}</strong>
      <span v-if="name !== user.email">{{ user.email }}</span>
      <div class="access-state">
        <span :class="{ online: user.is_active }">{{
          t(user.is_active ? 'adminUserPage.active' : 'adminUserPage.inactive')
        }}</span>
        <span v-if="user.is_superuser">{{ t('adminUserPage.admin') }}</span>
        <span v-if="user.oidc_provider">OIDC · {{ user.oidc_provider }}</span>
      </div>
    </div>
    <q-btn
      v-if="editable"
      round
      flat
      icon="mdi-pencil-outline"
      :aria-label="t('adminUserPage.editUser')"
      @click="$emit('edit', user.guid)"
    >
      <q-tooltip>{{ t('adminUserPage.editUser') }}</q-tooltip>
    </q-btn>
  </div>
</template>
<script setup>
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import UserAvatar from 'src/shared/components/UserAvatar.vue'
import { getDisplayName } from 'src/shared/utils/userDisplay'

const props = defineProps({
  user: { type: Object, required: true },
  editable: { type: Boolean, default: true },
})
defineEmits(['edit'])
const { t } = useI18n()
const name = computed(() => getDisplayName(props.user))
</script>
<style scoped lang="scss">
.account-head {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: clamp(14px, 3cqi, 21px);
}
.identity {
  display: grid;
  min-width: 0;
  flex: 1;
  gap: 3px;
  overflow-wrap: anywhere;
  color: #b8c0cb;
  font-size: 13px;
  line-height: 1.35;
  strong {
    font-weight: 580;
    color: #f5f5f5;
    font-size: 17px;
  }
}
.access-state {
  margin-top: 3px;
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
  font-size: 12px;
  span {
    border-radius: 6px;
    background: #ffffff0c;
    padding: 3px 7px;
  }
  .online {
    color: #7ee8b2;
    background: #1b9f5026;
  }
}
</style>
