<template>
  <a class="skip" :href="link ? '#features' : '#library'">Skip to features</a>
  <header>
    <a class="brand" href="/"
      ><img src="/assets/logo.png" width="38" height="38" alt="" />Streamarr</a
    >
    <nav v-if="!link" class="tour" aria-label="Feature tour">
      <a href="#library">Library</a>
      <a href="#gaming">Gaming</a>
      <a href="#automation">Automation</a>
      <a href="#sharing">Watch together</a>
    </nav>
    <nav aria-label="Main">
      <a v-if="link" href="#pricing">Pricing</a>
      <a v-else href="/link/" aria-label="Streamarr Link">Link</a>
      <a href="/docs/">Docs</a>
      <a class="github" :href="repo">GitHub ↗</a>
      <a class="outline" href="/#install">Install</a>
    </nav>
  </header>
  <Link v-if="link" />
  <Home v-else />
  <footer>
    <span>Streamarr · MIT</span>
    <a v-if="link" href="/">Home</a>
    <a v-else href="/link/">Streamarr Link</a>
    <a :href="repo">GitHub ↗</a>
    <a href="/assets/screenshots/credits/">Media credits</a>
    <a :href="repo + '/issues'">Report an issue</a>
  </footer>
</template>
<script setup>
import Home from './ProductHome.vue'
import Link from './ProductLink.vue'
defineProps({ link: Boolean })
const repo = 'https://github.com/luebke-dev/streamarr'
</script>
