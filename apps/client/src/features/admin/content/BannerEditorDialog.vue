<template>
  <q-dialog :model-value="true" :persistent="saving" @hide="emit('close')">
    <q-card class="banner-form" style="width: 540px; max-width: 94vw">
      <q-card-section class="text-h6">{{
        t(banner.guid ? 'adminBanners.editBanner' : 'adminBanners.createBanner')
      }}</q-card-section>
      <q-card-section class="q-pt-none">
        <q-form @submit.prevent="saveBanner" class="q-gutter-md">
          <q-input
            v-model="form.title"
            :label="$t('adminBanners.bannerTitle')"
            :rules="[(val) => !!val?.trim() || $t('adminBanners.titleRequired')]"
            maxlength="200"
            counter
            outlined
          />

          <q-input
            v-model="form.message"
            :label="$t('adminBanners.bannerMessage')"
            :rules="[(val) => !!val?.trim() || $t('adminBanners.messageRequired')]"
            type="textarea"
            maxlength="2000"
            counter
            outlined
            rows="4"
          />

          <q-select
            v-model="form.banner_type"
            :options="bannerTypeOptions"
            :label="$t('adminBanners.bannerType')"
            option-value="value"
            option-label="label"
            emit-value
            map-options
            outlined
          />

          <q-toggle
            v-model="form.is_active"
            :label="$t('adminBanners.isActive')"
            color="positive"
          />

          <q-toggle v-model="form.dismissible" :label="t('adminBanners.dismissible')" />
          <div class="text-subtitle2">{{ $t('adminBanners.schedule') }}</div>

          <q-input
            v-model="form.start_date"
            :label="$t('adminBanners.startDate')"
            outlined
            type="datetime-local"
            clearable
            :hint="$t('adminBanners.startDateHint')"
          />

          <q-input
            v-model="form.end_date"
            :label="$t('adminBanners.endDate')"
            outlined
            type="datetime-local"
            clearable
            :hint="t('adminBanners.endDateHint')"
            :rules="[
              (value) =>
                !value ||
                !form.start_date ||
                new Date(value) > new Date(form.start_date) ||
                t('adminBanners.invalidDates'),
            ]"
          />

          <!-- Preview -->
          <div class="text-subtitle2 q-mt-md">{{ $t('adminBanners.preview') }}</div>
          <BannerNotice
            preview
            rounded
            :banner="{
              ...form,
              title: form.title || t('adminBanners.bannerTitle'),
              message: form.message || t('adminBanners.bannerMessage'),
            }"
          />
          <!-- Actions -->
          <div class="row justify-end q-gutter-sm q-mt-md">
            <q-btn
              flat
              :label="$t('common.cancel')"
              color="grey-5"
              :disable="saving"
              v-close-popup
            />
            <q-btn
              type="submit"
              :label="$t('common.save')"
              color="primary"
              icon="mdi-content-save"
              :loading="saving"
            />
          </div>
        </q-form>
      </q-card-section>
    </q-card>
  </q-dialog>
</template>

<script setup>
import { ref, computed } from 'vue'
import { date, useQuasar } from 'quasar'
import { useI18n } from 'vue-i18n'
import BannerNotice from 'src/features/notifications/BannerNotice.vue'
import { createBanner, updateBanner } from './contentAdminService'

const { t } = useI18n()
const $q = useQuasar()
const { banner } = defineProps({ banner: { type: Object, required: true } })
const emit = defineEmits(['close', 'saved'])
const saving = ref(false)
const dateInput = (value) => (value ? date.formatDate(value, 'YYYY-MM-DDTHH:mm') : '')
const form = ref({
  title: banner.title ?? '',
  message: banner.message ?? '',
  banner_type: banner.banner_type ?? 'info',
  is_active: banner.is_active ?? true,
  dismissible: banner.dismissible ?? true,
  start_date: dateInput(banner.start_date),
  end_date: dateInput(banner.end_date),
})

const bannerTypeOptions = computed(() => [
  { value: 'info', label: t('adminBanners.types.info') },
  { value: 'warning', label: t('adminBanners.types.warning') },
  { value: 'error', label: t('adminBanners.types.error') },
  { value: 'success', label: t('adminBanners.types.success') },
])

async function saveBanner() {
  if (saving.value) return
  saving.value = true
  try {
    const data = {
      ...form.value,
      title: form.value.title.trim(),
      message: form.value.message.trim(),
    }
    // Editing the message must not round an existing timestamp or change its time zone.
    for (const field of ['start_date', 'end_date']) {
      if (banner.guid && (data[field] || '') === dateInput(banner[field])) delete data[field]
      else data[field] = data[field] ? new Date(data[field]).toISOString() : null
    }
    if (banner.guid) await updateBanner(banner.guid, data)
    else await createBanner(data)
    emit('saved')
  } catch {
    $q.notify({ type: 'negative', message: t('adminBanners.saveError') })
  } finally {
    saving.value = false
  }
}
</script>
