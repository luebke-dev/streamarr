{{/*
Common helpers — name, fullname, labels, image refs, secret refs.
*/}}

{{- define "streamarr.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "streamarr.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "streamarr.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "streamarr.labels" -}}
helm.sh/chart: {{ include "streamarr.chart" . }}
app.kubernetes.io/name: {{ include "streamarr.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end -}}

{{/*
Per-component selector labels. Pass a dict { "ctx": ., "component": "backend-python" }.
*/}}
{{- define "streamarr.selectorLabels" -}}
app.kubernetes.io/name: {{ include "streamarr.name" .ctx }}
app.kubernetes.io/instance: {{ .ctx.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{- define "streamarr.componentLabels" -}}
{{ include "streamarr.labels" .ctx }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{/*
Service hostname helpers — unqualified, relies on cluster DNS within the
release namespace. Postgres / Redis / Elasticsearch use the chart-managed
StatefulSets; the helpers stay valid even if the user later swaps them out
for external endpoints by setting `*.enabled=false` and overriding the URLs.
*/}}
{{- define "streamarr.postgresHost" -}}
{{- if .Values.postgres.enabled -}}
{{- printf "%s-postgres" (include "streamarr.fullname" .) -}}
{{- else -}}
{{- required "postgres.external.host is required when postgres.enabled=false" .Values.postgres.external.host -}}
{{- end -}}
{{- end -}}

{{- define "streamarr.postgresPort" -}}
{{- if .Values.postgres.enabled -}}
{{- .Values.postgres.service.port -}}
{{- else -}}
{{- .Values.postgres.external.port -}}
{{- end -}}
{{- end -}}

{{- define "streamarr.postgresUser" -}}
{{- if .Values.postgres.enabled -}}
{{- .Values.postgres.user -}}
{{- else -}}
{{- .Values.postgres.external.user -}}
{{- end -}}
{{- end -}}

{{- define "streamarr.postgresDatabase" -}}
{{- if .Values.postgres.enabled -}}
{{- .Values.postgres.database -}}
{{- else -}}
{{- .Values.postgres.external.database -}}
{{- end -}}
{{- end -}}

{{/*
Render the env entry that pulls the postgres password out of a Secret. For
the in-tree cluster we use the chart-managed Secret; for an external one we
reference the user's existing secret (e.g. CloudNativePG's `<cluster>-app`).
*/}}
{{- define "streamarr.postgresPasswordEnv" -}}
- name: POSTGRES_PASSWORD
  valueFrom:
    secretKeyRef:
{{- if .Values.postgres.enabled }}
      name: {{ include "streamarr.secretName" . }}
      key: postgres-password
{{- else }}
      name: {{ required "postgres.external.existingSecret.name is required when postgres.enabled=false" .Values.postgres.external.existingSecret.name | quote }}
      key: {{ .Values.postgres.external.existingSecret.passwordKey | quote }}
{{- end }}
{{- end -}}

{{- define "streamarr.redisHost" -}}
{{- printf "%s-redis" (include "streamarr.fullname" .) -}}
{{- end -}}

{{- define "streamarr.elasticsearchHost" -}}
{{- printf "%s-elasticsearch" (include "streamarr.fullname" .) -}}
{{- end -}}

{{- define "streamarr.backendHost" -}}
{{- printf "%s-backend" (include "streamarr.fullname" .) -}}
{{- end -}}

{{- define "streamarr.coordinatorHost" -}}
{{- printf "%s-coordinator" (include "streamarr.fullname" .) -}}
{{- end -}}

{{/* Preserve the original game permissions on upgrades. */}}
{{- define "streamarr.games" -}}
{{- if or .Values.coordinator.gaming .Values.coordinator.enabled -}}true{{- end -}}
{{- end -}}

{{- define "streamarr.secretName" -}}
{{- if .Values.secrets.existingSecret -}}
{{- .Values.secrets.existingSecret -}}
{{- else -}}
{{- printf "%s-secrets" (include "streamarr.fullname" .) -}}
{{- end -}}
{{- end -}}

{{/*
Render an image reference. Pass a dict with { "registry": "...", "repository": "...", "tag": "..." }.
Falls back to global.imageRegistry when registry is empty.
*/}}
{{- define "streamarr.image" -}}
{{- $registry := default .ctx.Values.global.imageRegistry .img.registry -}}
{{- $repo := .img.repository -}}
{{- $tag := default "latest" .img.tag -}}
{{- if and (not $registry) (hasPrefix "streamarr-" $repo) -}}
{{- $registry = "ghcr.io/luebke-dev" -}}
{{- end -}}
{{- if $registry -}}
{{- printf "%s/%s:%s" $registry $repo $tag -}}
{{- else -}}
{{- printf "%s:%s" $repo $tag -}}
{{- end -}}
{{- end -}}

{{/*
Render `imagePullSecrets:`. Accepts both shapes — a list of plain
strings or the canonical Helm `[{name: "..."}]` dict form — so callers
can use whichever feels natural without tripping over Go's default
template rendering of map values.
*/}}
{{- define "streamarr.imagePullSecrets" -}}
{{- with .Values.global.imagePullSecrets -}}
imagePullSecrets:
{{- range . }}
{{- if kindIs "string" . }}
  - name: {{ . }}
{{- else if kindIs "map" . }}
  - name: {{ .name }}
{{- end }}
{{- end }}
{{- end -}}
{{- end -}}

{{/*
Common environment variables shared by backend-python / worker / scheduler.
Pulls passwords from the Secret produced by secrets.yaml.
*/}}
{{- define "streamarr.commonEnv" -}}
- name: POSTGRES_USER
  value: {{ include "streamarr.postgresUser" . | quote }}
- name: POSTGRES_DB
  value: {{ include "streamarr.postgresDatabase" . | quote }}
{{ include "streamarr.postgresPasswordEnv" . }}
- name: SECRET_KEY
  valueFrom:
    secretKeyRef:
      name: {{ include "streamarr.secretName" . }}
      key: secret-key
- name: COORDINATOR_JWT_SECRET
  valueFrom:
    secretKeyRef:
      name: {{ include "streamarr.secretName" . }}
      key: coordinator-jwt-secret
- name: DOWNLOADER_WEBHOOK_SECRET
  valueFrom:
    secretKeyRef:
      name: {{ include "streamarr.secretName" . }}
      key: downloader-webhook-secret
- name: STREAMARR_PUSH_BRIDGE_URL
  value: {{ .Values.global.pushBridgeUrl | quote }}
- name: REDIS_URL
  value: "redis://{{ include "streamarr.redisHost" . }}:{{ .Values.redis.service.port }}/0"
- name: ELASTICSEARCH_HOST
  value: {{ include "streamarr.elasticsearchHost" . | quote }}
- name: ELASTICSEARCH_PORT
  value: {{ .Values.elasticsearch.service.port | quote }}
- name: COORDINATOR_URL
  value: "http://{{ include "streamarr.coordinatorHost" . }}.{{ .Release.Namespace }}.svc.{{ .Values.global.clusterDomain }}:{{ .Values.coordinator.service.apiPort }}"
- name: STREAMARR_RETRO_IMAGE
  value: {{ include "streamarr.image" (dict "ctx" . "img" .Values.coordinator.retroImage) | quote }}
- name: STREAMARR_LINUX_IMAGE
  value: {{ include "streamarr.image" (dict "ctx" . "img" .Values.coordinator.linuxImage) | quote }}
- name: STREAMARR_WINE_IMAGE
  value: {{ include "streamarr.image" (dict "ctx" . "img" .Values.coordinator.wineImage) | quote }}
- name: STREAMARR_SWITCH_IMAGE
  value: {{ include "streamarr.image" (dict "ctx" . "img" .Values.coordinator.switchImage) | quote }}
- name: STREAMARR_SWITCH2_IMAGE
  value: {{ include "streamarr.image" (dict "ctx" . "img" .Values.coordinator.switch2Image) | quote }}
- name: STREAMARR_PS5_IMAGE
  value: {{ include "streamarr.image" (dict "ctx" . "img" .Values.coordinator.ps5Image) | quote }}
- name: STREAMARR_XVALKYRIE_IMAGE
  value: {{ include "streamarr.image" (dict "ctx" . "img" .Values.coordinator.xvalkyrieImage) | quote }}
- name: COORDINATOR_PUBLIC_URL
  value: {{ .Values.coordinator.publicUrl | quote }}
- name: COORDINATOR_DEFAULT_RUNTIME_PROFILE
  value: {{ .Values.coordinator.defaultRuntimeProfile | quote }}
{{- end -}}

{{- define "streamarr.databaseUrlAsync" -}}
postgresql+asyncpg://$(POSTGRES_USER):$(POSTGRES_PASSWORD)@{{ include "streamarr.postgresHost" . }}:{{ include "streamarr.postgresPort" . }}/$(POSTGRES_DB)
{{- end -}}

{{- define "streamarr.databaseUrlSync" -}}
postgresql://$(POSTGRES_USER):$(POSTGRES_PASSWORD)@{{ include "streamarr.postgresHost" . }}:{{ include "streamarr.postgresPort" . }}/$(POSTGRES_DB)
{{- end -}}

{{/*
Shared data at identical mount paths across workloads.
*/}}
{{- define "streamarr.dataVolumeKeys" -}}
library
downloads
cache
temp
users
backups
{{- end -}}

{{- define "streamarr.dataVolumes" -}}
{{- $base := .Values.persistence.hostPath.base -}}
{{- $mode := default "pvc" .Values.persistence.mode -}}
{{- range $key := splitList "\n" (include "streamarr.dataVolumeKeys" .) }}
{{- $key := trim $key }}{{- if $key }}
- name: {{ $key }}
  {{- if eq $mode "hostPath" }}
  hostPath:
    path: {{ $base }}/data/{{ $key }}
    type: DirectoryOrCreate
  {{- else }}
  persistentVolumeClaim:
    claimName: {{ include "streamarr.fullname" $ }}-{{ $key }}
  {{- end }}
{{- end }}{{- end }}
{{- end -}}

{{- define "streamarr.dataVolumeMounts" -}}
- { name: library,   mountPath: /library }
- { name: downloads, mountPath: /downloads }
- { name: cache,     mountPath: /cache }
- { name: temp,      mountPath: /temp }
- { name: users,     mountPath: /user-data }
- { name: backups,   mountPath: /backups }
{{- end -}}
