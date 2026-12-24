<template>
  <div class="feature-section">
    <h3>{{ t('acquisition.issueActions') }}</h3>
    <p class="form-note">{{ t('acquisition.issueHint') }}</p>
    <SettingsForm
      ref="issues"
      :label="t('common.save')"
      :load="loadIssues"
      :save="saveIssues"
      v-slot="{ values, saving }"
    >
      <div class="fields">
        <q-select
          v-for="(label, reason) in issueReasons"
          :key="reason"
          outlined
          dense
          :disable="saving"
          :label="t(label)"
          v-model="values.actions[reason]"
          :options="choices(['manual', 'search', 'download'])"
          emit-value
          map-options
        />
      </div>
    </SettingsForm>
  </div>
  <div class="feature-section">
    <h3>{{ t('acquisition.requestPolicy') }}</h3>
    <p class="form-note">{{ t('acquisition.requestHint') }}</p>
    <SettingsForm
      ref="requests"
      :label="t('common.save')"
      :load="loadPolicy"
      :save="savePolicy"
      v-slot="{ values: { policy, groups, users }, saving }"
    >
      <q-select
        outlined
        dense
        v-model="policy.approve_groups"
        :options="groups"
        option-value="guid"
        option-label="name"
        multiple
        use-chips
        emit-value
        map-options
        :disable="saving"
        :label="t('acquisition.automaticApprovalForGroups')"
      />
      <div class="fields three">
        <q-input
          outlined
          dense
          v-model.number="policy.days"
          type="number"
          min="1"
          max="365"
          :label="t('acquisition.rollingDays')"
          required
          :disable="saving"
        />
        <q-input
          outlined
          dense
          v-model.number="policy.movie_limit"
          type="number"
          min="0"
          max="10000"
          :label="t('acquisition.movies')"
          required
          :disable="saving"
        />
        <q-input
          outlined
          dense
          v-model.number="policy.show_limit"
          type="number"
          min="0"
          max="10000"
          :label="t('acquisition.episodes')"
          required
          :disable="saving"
        />
      </div>
      <p class="form-note">{{ t('acquisition.quotaHint') }}</p>
      <div v-for="(quota, index) in policy.quotas" :key="index" class="rule">
        <div class="fields">
          <q-select
            outlined
            dense
            class="full"
            v-model="quota.subject"
            :options="[...groups, ...users]"
            option-value="guid"
            option-label="name"
            emit-value
            map-options
            :disable="saving"
            hide-bottom-space
            :label="t('acquisition.groupOrUser')"
            :rules="[required]"
          />
          <q-input
            outlined
            dense
            v-model.number="quota.movies"
            type="number"
            min="0"
            max="10000"
            :disable="saving"
            :label="t('acquisition.movies')"
            required
          />
          <q-input
            outlined
            dense
            v-model.number="quota.episodes"
            type="number"
            min="0"
            max="10000"
            :disable="saving"
            :label="t('acquisition.episodes')"
            required
          />
        </div>
        <q-btn
          round
          flat
          icon="mdi-trash-can-outline"
          :disable="saving"
          :aria-label="t('common.delete') + ' ' + t('acquisition.quota')"
          @click="policy.quotas.splice(index, 1)"
        />
      </div>
      <q-btn
        class="add"
        outline
        no-caps
        icon="mdi-plus"
        :label="t('acquisition.quota')"
        :disable="saving || policy.quotas.length >= 500"
        @click="policy.quotas.push({ subject: null, movies: 0, episodes: 0 })"
      />
      <q-separator dark />
      <q-select
        dense
        outlined
        :disable="saving"
        v-model="policy.import_mode"
        :label="t('acquisition.importMode')"
        :options="choices(['register', 'library', 'hardlink'])"
        emit-value
        map-options
      />
      <p v-if="policy.import_mode === 'hardlink'" class="form-note">
        {{ t('acquisition.hardlinkHint') }}
      </p>
      <h3>{{ t('acquisition.tagsAndQualityProfiles') }}</h3>
      <div v-for="(rule, index) in policy.assignments" :key="index" class="rule">
        <div class="fields">
          <q-select
            outlined
            dense
            v-model="rule.category"
            :disable="saving"
            :label="t('acquisition.libraryType')"
            :options="categories"
            emit-value
            map-options
          />
          <q-input
            outlined
            dense
            v-model.trim="rule.contains"
            maxlength="100"
            :disable="saving"
            :label="t('acquisition.metadataContains')"
            :rules="[required]"
            hide-bottom-space
          />
          <q-input
            outlined
            dense
            v-model.trim="rule.tag"
            maxlength="60"
            :disable="saving"
            :label="t('acquisition.tag')"
            :rules="[required]"
            hide-bottom-space
          />
          <q-select
            outlined
            dense
            v-model="rule.profile"
            :disable="saving"
            :label="t('acquisition.profile')"
            :options="choices(['inherit', 'standard', 'favorites'])"
            emit-value
            map-options
          />
        </div>
        <q-btn
          round
          flat
          icon="mdi-trash-can-outline"
          :disable="saving"
          :aria-label="t('common.delete') + ' ' + t('acquisition.rule')"
          @click="policy.assignments.splice(index, 1)"
        />
      </div>
      <q-btn
        class="add"
        outline
        no-caps
        icon="mdi-plus"
        :label="t('acquisition.rule')"
        :disable="saving || policy.assignments.length >= 100"
        @click="
          policy.assignments.push({ contains: '', category: '*', tag: '', profile: 'inherit' })
        "
      />
    </SettingsForm>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import SettingsForm from './SettingsForm.vue'
import { acquisitionRequest, issueReasons } from 'src/features/acquisition/useAcquisition'

const { t } = useI18n()
const requests = ref(null)
const issues = ref(null)
const categories = computed(() => [
  { value: '*', label: t('acquisition.all') },
  { value: 'MOVIES', label: t('acquisition.movies') },
  { value: 'SHOWS', label: t('shows') },
])
function choices(keys) {
  return keys.map((value) => ({ value, label: t('acquisition.options.' + value) }))
}
function required(value) {
  return Boolean(value?.trim()) || t('acquisition.required')
}
const loadIssues = () => acquisitionRequest('issue-policy')
const saveIssues = (data) => acquisitionRequest('issue-policy', { method: 'put', data })
const loadPolicy = () => acquisitionRequest('policy')
async function savePolicy(values) {
  const policy = await acquisitionRequest('policy', { method: 'put', data: values.policy })
  return { ...values, policy }
}
defineExpose({ reload: () => Promise.all([requests.value?.reload(), issues.value?.reload()]) })
</script>
<style scoped>
.settings-form {
  margin-top: 18px;
}
.rule {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: start;
  gap: 8px;
}
.add {
  justify-self: start;
}
</style>
