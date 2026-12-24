<template>
  <AdminPanel icon="mdi-play-circle-outline" :title="t('editUser.playbackPreferences')">
    <div class="access-body">
      <SettingsForm
        :key="userGuid"
        :load="read"
        :save="save"
        :label="t('editUser.savePlaybackPreferences')"
        v-slot="{ values, saving }"
      >
        <PlaybackSkipFields
          :prefs="values"
          :busy="saving"
          @change="Object.assign(values, $event)"
        />
      </SettingsForm>
    </div>
  </AdminPanel>
</template>
<script setup>
import { useI18n } from 'vue-i18n'
import {
  getUserPlaybackPreferences,
  updateUserPlaybackPreferences,
} from 'src/features/admin/access/accessAdminService'
import PlaybackSkipFields from 'src/features/playback/markers/PlaybackSkipFields.vue'
import AdminPanel from 'src/features/admin/common/AdminPanel.vue'
import SettingsForm from 'src/features/admin/configuration/SettingsForm.vue'
const props = defineProps({ userGuid: { type: String, required: true } })
const { t } = useI18n()
const read = () => getUserPlaybackPreferences(props.userGuid)
const save = (values) => updateUserPlaybackPreferences(props.userGuid, values)
</script>
