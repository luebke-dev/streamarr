<template>
  <AdminAccessDirectory :add-label="t('adminUsers.addUser')" :sort-fields="sortFields">
    <template #caption="{ row }">
      <q-item-label v-if="row.email !== getDisplayName(row)" caption class="email">{{
        row.email
      }}</q-item-label>
      <q-item-label caption class="account-meta">
        <span v-if="row.is_superuser" class="admin-label">
          <q-icon name="mdi-shield-account-outline" size="15px" />
          {{ t('adminCreateUser.administrator') }}
        </span>
        <span v-if="row.created_at">
          {{ t('adminUsers.colCreated') }} {{ new Date(row.created_at).toLocaleDateString(locale) }}
        </span>
      </q-item-label>
    </template>
  </AdminAccessDirectory>
</template>
<script setup>
import { useI18n } from 'vue-i18n'
import AdminAccessDirectory from 'src/features/admin/access/AdminAccessDirectory.vue'
import { getDisplayName } from 'src/shared/utils/userDisplay'
const { t, locale } = useI18n()
const sortFields = [
  { key: 'created_at', label: 'adminUsers.colCreated' },
  { key: 'first_name', label: 'adminUsers.colFirstName' },
  { key: 'last_name', label: 'adminUsers.colLastName' },
  { key: 'email', label: 'adminUsers.colEmail' },
  { key: 'is_active', label: 'adminUsers.colActive' },
  { key: 'is_superuser', label: 'adminUsers.colRole' },
]
</script>
<style scoped>
.email {
  color: #bec2c9;
}
.account-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
}
.admin-label {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  color: #91caff;
}
</style>
