<template>
  <div class="gaming-settings">
    <DesktopStreamSettings v-if="desktop" />
    <GameDeviceSettings v-else />
    <GameSettingsGroup :title="t('settings.gameBroadcast')">
      <TwitchSettings />
      <BroadcastInputs v-if="desktop" />
    </GameSettingsGroup>
  </div>
</template>
<script setup>
import { useI18n } from 'vue-i18n'
import { isDesktopApp } from 'src/utils/desktopPlatform'
import DesktopStreamSettings from './DesktopStreamSettings.vue'
import GameDeviceSettings from './GameDeviceSettings.vue'
import GameSettingsGroup from './GameSettingsGroup.vue'
import TwitchSettings from './TwitchSettings.vue'
import BroadcastInputs from './BroadcastInputs.vue'

const { t } = useI18n()
const desktop = isDesktopApp()
</script>
