<template>
  <div class="service-entry admin-card" role="listitem">
    <q-item class="service" tag="div" role="group" :aria-label="label">
      <q-item-section avatar>
        <slot name="avatar"><q-icon :name="icon" size="21px" class="admin-glyph" /></slot>
      </q-item-section>
      <q-item-section>
        <q-item-label class="service-name">
          <router-link v-if="to" class="name name-link" :to="to" :title="label">{{
            label
          }}</router-link>
          <span v-else class="name" :title="label">{{ label }}</span>
          <slot name="badge" />
        </q-item-label>
        <slot name="caption" />
      </q-item-section>
      <slot name="actions">
        <q-item-section v-if="editable" side>
          <q-btn
            v-if="embedded"
            round
            flat
            icon="mdi-pencil-outline"
            :aria-label="t('common.edit') + ' ' + label"
            @click="emit('edit')"
          />
          <q-btn
            v-else
            flat
            round
            icon="mdi-dots-vertical"
            :aria-label="t('common.actions') + ' ' + label"
          >
            <q-menu dark auto-close class="service-menu">
              <q-list>
                <q-item>
                  <q-item-section>
                    <q-item-label class="name">{{ label }}</q-item-label>
                    <q-item-label v-if="host" caption>{{ host }}</q-item-label>
                    <q-item-label v-if="info" caption>{{ info }}</q-item-label>
                  </q-item-section>
                </q-item>
                <q-separator dark />
                <slot name="menu" />
                <q-item clickable @click="emit('edit')">
                  <q-item-section avatar><q-icon name="mdi-pencil-outline" /></q-item-section>
                  <q-item-section>{{ t('common.edit') }}</q-item-section>
                </q-item>
                <q-item v-if="removable" clickable class="text-red-4" @click="emit('remove')">
                  <q-item-section avatar><q-icon name="mdi-trash-can-outline" /></q-item-section>
                  <q-item-section>{{ t('common.delete') }}</q-item-section>
                </q-item>
              </q-list>
            </q-menu>
          </q-btn>
        </q-item-section>
      </slot>
    </q-item>
    <slot />
  </div>
</template>
<script setup>
import { useI18n } from 'vue-i18n'
defineProps({
  embedded: Boolean,
  editable: { type: Boolean, default: true },
  label: { type: String, required: true },
  icon: String,
  to: String,
  removable: { type: Boolean, default: true },
  host: String,
  info: String,
})
const emit = defineEmits(['edit', 'remove'])
const { t } = useI18n()
</script>
<style scoped lang="scss">
.service-entry {
  background: var(--admin-panel, #101010);
  container: services / inline-size;
  min-width: 0;
  border-radius: 15px;
}
.service {
  padding: 14px var(--inset);
  min-height: 74px;
  .q-item__section--avatar {
    padding: 0;
    min-width: 50px;
  }
  .q-item__section--side:last-child {
    padding-left: 8px;
  }
  .service-name {
    display: flex;
    align-items: center;
    gap: 7px;
  }
  .name-link {
    color: inherit;
    text-decoration: none;
    &:hover,
    &:focus-visible {
      text-decoration: underline;
      color: #8bc6ff;
    }
  }
  .name {
    min-width: 0;
    font-weight: 550;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .q-item__label {
    overflow-wrap: anywhere;
  }
}
.service-menu {
  max-width: min(360px, 92vw);
  overflow-wrap: anywhere;
  .q-item__section--avatar {
    min-width: 36px;
  }
}
@container services (max-width: 360px) {
  .service {
    .q-item__section--avatar {
      min-width: 40px;
    }
    .admin-glyph {
      width: 31px;
      height: 31px;
    }
    .name {
      font-size: 13px;
    }
  }
}
</style>
