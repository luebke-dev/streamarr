<template>
  <q-input
    v-model.trim="firstName"
    autocomplete="given-name"
    :label="t('registerPage.firstName')"
    :dense="dense"
    outlined
    dark
    lazy-rules
    hide-bottom-space
    :rules="[(val) => !!val?.trim() || t('registerPage.firstNameRequired')]"
  >
    <template v-if="icons" #prepend><q-icon name="mdi-account" /></template>
  </q-input>
  <q-input
    v-model.trim="lastName"
    autocomplete="family-name"
    :label="t('registerPage.lastName')"
    :dense="dense"
    outlined
    dark
    lazy-rules
    hide-bottom-space
    :rules="[(val) => !!val?.trim() || t('registerPage.lastNameRequired')]"
  >
    <template v-if="icons" #prepend><q-icon name="mdi-account-outline" /></template>
  </q-input>
  <q-input
    v-model.trim="email"
    type="email"
    autocomplete="email"
    autocapitalize="off"
    spellcheck="false"
    :label="t('registerPage.email')"
    :dense="dense"
    outlined
    dark
    lazy-rules
    hide-bottom-space
    :rules="[
      (val) => !!val || t('registerPage.emailRequired'),
      (val) => isValidEmail(val) || t('registerPage.emailInvalid'),
    ]"
  >
    <template v-if="icons" #prepend><q-icon name="mdi-at" /></template>
  </q-input>
</template>

<script setup>
import { useI18n } from 'vue-i18n'
import { isValidEmail } from 'src/shared/utils/email'

defineProps({ dense: Boolean, icons: Boolean })
const firstName = defineModel('firstName', { type: String, required: true })
const lastName = defineModel('lastName', { type: String, required: true })
const email = defineModel('email', { type: String, required: true })
const { t } = useI18n()
</script>
