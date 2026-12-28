<template>
  <div class="access-stack">
    <UserEffectivePermissionsCard ref="effective" :user-guid="user.guid" />
    <UserGroupMembership :user="user" @saved="effective?.refresh()" />
    <UserPermissionOverridesForm
      :user-guid="user.guid"
      :administrator="user.is_superuser"
      :group-restricts-launchers="effective?.groupRestrictsLaunchers"
      :server-limits="effective?.serverLimits"
      :server-age="effective?.serverAge"
      @saved="effective?.refresh()"
    />
    <q-card flat class="admin-card">
      <q-expansion-item v-model="mcpExpanded" icon="mdi-connection" :label="t('mcp.title')">
        <IntegrationAccess
          v-if="mcpExpanded"
          :key="user.guid"
          :user-guid="user.guid"
          class="q-pa-md"
        />
      </q-expansion-item>
    </q-card>
  </div>
</template>
<script setup>
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import UserGroupMembership from 'src/features/admin/users/UserGroupMembership.vue'
import IntegrationAccess from 'src/features/account/integrations/IntegrationAccess.vue'
import UserEffectivePermissionsCard from 'src/features/admin/users/UserEffectivePermissionsCard.vue'
import UserPermissionOverridesForm from 'src/features/admin/users/UserPermissionOverridesForm.vue'

defineProps({ user: { type: Object, required: true } })
const { t } = useI18n()
const mcpExpanded = ref(false)
const effective = ref(null)
</script>
