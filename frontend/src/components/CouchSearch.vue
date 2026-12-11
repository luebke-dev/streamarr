<template>
  <q-dialog v-model="open" @before-show="query = ''">
    <q-card class="tv-search">
      <div class="row items-center q-mb-md">
        <h2 class="text-h5 q-ma-none">{{ $t('moviesPage.search') }}</h2>
        <q-space />
        <q-btn flat round icon="mdi-close" :aria-label="$t('couch.back')" v-close-popup />
      </div>
      <input
        v-model="query"
        type="search"
        maxlength="100"
        :placeholder="$t('indexPage.searchPlaceholder')"
        @keydown.enter.prevent="submit"
      />
      <div class="tv-keys">
        <q-btn
          v-for="letter in alphabet"
          :key="letter"
          flat
          :data-tv-default="letter === 'A' ? '' : undefined"
          :label="letter"
          @click="append(letter.toLowerCase())"
        />
        <q-btn flat class="span-3" :label="$t('couch.space')" @click="append(' ')" />
        <q-btn
          flat
          class="span-2"
          icon="mdi-backspace-outline"
          :aria-label="$t('couch.erase')"
          @click="query = query.slice(0, -1)"
        />
        <q-btn
          unelevated
          class="span-4"
          color="primary"
          icon="mdi-magnify"
          :disable="query.trim().length < 2"
          :label="$t('moviesPage.search')"
          @click="submit"
        />
      </div>
    </q-card>
  </q-dialog>
</template>
<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
const open = defineModel({ type: Boolean })
const query = ref('')
const router = useRouter()
const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890'
function append(letter) {
  if (query.value.length < 100) query.value += letter
}
function submit() {
  const q = query.value.trim()
  if (q.length < 2) return
  open.value = false
  router.push({ path: '/search', query: { q } })
}
</script>
<style scoped lang="scss">
.tv-search {
  width: min(94vw, 46rem);
  max-width: 94vw;
  padding: clamp(16px, 3vw, 32px);
  background: #131b29;
  color: white;
  border-radius: 20px;
  input {
    width: 100%;
    font-size: 1.4rem;
    background: #0a101b;
    color: white;
    border: 1px solid #53637b;
    border-radius: 10px;
    padding: 12px 16px;
    margin-bottom: 16px;
  }
}
.tv-keys {
  display: grid;
  grid-template-columns: repeat(9, minmax(0, 1fr));
  gap: clamp(4px, 0.6vw, 10px);
  .q-btn {
    padding: 0;
    min-height: clamp(38px, 7vh, 60px);
    border-radius: 9px;
    font-size: clamp(0.85rem, 1.4vw, 1.25rem);
  }
  .q-btn--flat {
    background: #223047;
  }
  @for $i from 2 through 4 {
    .span-#{$i} {
      grid-column: span $i;
    }
  }
}
</style>
