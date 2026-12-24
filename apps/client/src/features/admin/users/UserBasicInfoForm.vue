<template>
  <q-form class="access-stack" @submit="$emit('submit')">
    <AdminPanel icon="mdi-account-outline" :title="t('editUser.accountInfo')">
      <div class="access-body access-stack" :inert="loading">
        <q-input
          v-model.trim="model.first_name"
          :label="t('editUser.firstName')"
          :rules="[(value) => !!value || t('editUser.firstNameRequired')]"
          name="first_name"
          autocomplete="off"
          hide-bottom-space
          dense
          outlined
        />
        <q-input
          v-model.trim="model.last_name"
          :label="t('editUser.lastName')"
          :rules="[(value) => !!value || t('editUser.lastNameRequired')]"
          name="last_name"
          autocomplete="off"
          hide-bottom-space
          dense
          outlined
        />
        <q-input
          v-model.trim="model.email"
          :label="t('editUser.email')"
          type="email"
          :rules="[
            (value) => !!value || t('editUser.emailRequired'),
            (value) => /.+@.+\..+/.test(value) || t('editUser.emailInvalid'),
          ]"
          name="email"
          autocomplete="off"
          hide-bottom-space
          dense
          outlined
        />
        <PasswordField
          v-model="model.password"
          :label="t('editUser.password')"
          dense
          :hint="t(create ? 'adminCreateUser.passwordHint' : 'editUser.passwordHint')"
          autocomplete="new-password"
        />
        <div class="toggles">
          <q-toggle v-model="model.is_active" :label="t('editUser.active')" />
          <q-toggle v-model="model.is_superuser" :label="t('editUser.superuser')" />
        </div>
      </div>
    </AdminPanel>
    <AdminPanel v-if="!create" icon="mdi-translate" :title="t('editUser.languageSettings')">
      <div class="access-body access-stack" :inert="loading">
        <q-select
          v-model="model.ui_language"
          :options="UI_LANGUAGES"
          :label="t('editUser.uiLanguage')"
          outlined
          dense
          emit-value
          map-options
        />
        <LanguagePrioritySelector
          v-model="model.audio_languages"
          :options="MEDIA_LANGUAGES"
          :label="t('editUser.audioLanguages')"
          :hint="t('editUser.audioLanguagesHint')"
          dense
        />
        <q-select
          v-model="model.subtitle_language"
          :options="SUBTITLE_LANGUAGES"
          :label="t('editUser.subtitleLanguage')"
          outlined
          dense
          emit-value
          map-options
          clearable
          :hint="t('editUser.subtitleHint')"
        />
      </div>
    </AdminPanel>
    <div class="access-actions">
      <q-btn no-caps flat :label="t('common.cancel')" :disable="loading" @click="$emit('cancel')" />
      <q-btn
        type="submit"
        icon="mdi-check"
        no-caps
        unelevated
        color="primary"
        :label="t(create ? 'adminCreateUser.createUser' : 'editUser.save')"
        :loading="loading"
      />
    </div>
  </q-form>
</template>
<script setup>
import { useI18n } from 'vue-i18n'
import AdminPanel from 'src/features/admin/common/AdminPanel.vue'
import PasswordField from 'src/shared/components/PasswordField.vue'
import LanguagePrioritySelector from 'src/shared/components/LanguagePrioritySelector.vue'
import { MEDIA_LANGUAGES, SUBTITLE_LANGUAGES, UI_LANGUAGES } from 'src/shared/utils/mediaLanguages'
defineProps({ loading: Boolean, create: Boolean })
defineEmits(['submit', 'cancel'])
const model = defineModel({ type: Object, required: true })
const { t } = useI18n()
</script>
<style scoped>
.toggles {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 20px;
}
</style>
