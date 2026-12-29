<template>
  <div class="streamarr-brand row items-center no-wrap">
    <img src="/icons/streamarr.svg" width="48" height="48" alt="" />
    <div>
      <strong>Streamarr</strong>
      <span v-if="!compact" class="text-grey-5" lang="en">{{ slogan }}</span>
    </div>
  </div>
</template>

<script setup>
defineProps({ compact: Boolean })
const slogan = process.env.STREAMARR_SLOGAN
</script>

<style scoped>
.streamarr-brand {
  gap: 12px;
  text-align: left;
  line-height: 1.4;
  font-size: 0.875rem;
  text-wrap: balance;
}

.streamarr-brand strong {
  display: block;
  color: white;
  font-size: 1.5rem;
  letter-spacing: -0.04em;
}
</style>
