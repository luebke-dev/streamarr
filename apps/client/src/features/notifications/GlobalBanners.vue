<template>
  <div v-if="bannerStore.hasBanners" class="global-banners-container">
    <BannerNotice
      v-for="banner in bannerStore.visibleBanners"
      :key="banner.guid"
      class="global-banner"
      :banner="banner"
      @dismiss="dismissBanner(banner.guid)"
    />
  </div>
</template>

<script setup>
import BannerNotice from './BannerNotice.vue'
import { onMounted, watch } from 'vue'
import { useBannerStore } from 'src/features/notifications/banners'
import { useAuthStore } from 'src/shared/session/auth'
import { logger } from 'src/shared/utils/logger'

const bannerStore = useBannerStore()
const authStore = useAuthStore()

const dismissBanner = async (bannerGuid) => {
  try {
    await bannerStore.dismissBanner(bannerGuid)
  } catch (error) {
    logger.error('Error dismissing banner:', error)
  }
}

const loadBanners = async () => {
  if (authStore.isAuthenticated) {
    await bannerStore.fetchActiveBanners()
  } else {
    bannerStore.clearBanners()
  }
}

onMounted(loadBanners)
watch(() => authStore.isAuthenticated, loadBanners)
</script>

<style lang="scss" scoped>
.global-banners-container {
  width: 100%;
}

.global-banner {
  border-radius: 0;
  margin-bottom: 0;

  &:not(:last-child) {
    border-bottom: 1px solid rgba(255, 255, 255, 0.1);
  }
}
</style>
