export const LIBRARY_OPTIONS = ['movies', 'series', 'games', 'books', 'music']

export const VIDEO_QUALITY_OPTIONS = [
  { label: 'SD', value: 'sd' },
  { label: 'HD (720p)', value: 'hd' },
  { label: 'Full HD (1080p)', value: 'fhd' },
  { label: 'UHD (4K)', value: 'uhd' },
]

export function buildAudioQualityOptions(t) {
  return [
    { label: t('adminGroups.audioLossy'), value: 'lossy' },
    { label: t('adminGroups.audioLossless'), value: 'lossless' },
  ]
}

export function buildPeriodOptions(t) {
  return [
    { label: t('adminGroups.perMinute'), value: 1 },
    { label: t('adminGroups.perHour'), value: 60 },
    { label: t('adminGroups.perDay'), value: 1440 },
    { label: t('adminGroups.perWeek'), value: 10080 },
    { label: t('adminGroups.perMonth'), value: 43200 },
  ]
}

// The same fields appear in server defaults, groups and individual overrides.
export const STREAM_LIMITS = [
  ['max_concurrent_streams', 'maxConcurrentStreams'],
  ['max_game_streams', 'maxGameStreams'],
  ['max_concurrent_transcodings', 'maxConcurrentTranscodings'],
]

export const RATE_LIMITS = [
  ['offline_download', 'offlineDownloadLimit', 1440],
  ['prefetch', 'prefetchLimit', 1440],
  ['on_demand_fetch', 'onDemandFetchLimit', 1440],
  ['indexer_api_requests', 'indexerApiRequestsLimit', 60],
  ['indexer_downloads', 'indexerDownloadsLimit', 1440],
  ['playback', 'playbackLimit', 1440],
]

export function buildLibraryOptions(t) {
  return LIBRARY_OPTIONS.map((value) => ({ value, label: t(value === 'series' ? 'shows' : value) }))
}

// Null inherits a limit on an account. Zero is an explicit restriction, and
// an empty library selection denies access. Keep those values distinct.
export function permissionDefaults(individual = false) {
  const values = {
    allowed_libraries: individual ? null : [],
    mcp_enabled: individual ? null : true,
    max_concurrent_streams: individual ? null : 1,
    max_game_streams: individual ? null : 0,
    max_concurrent_transcodings: individual ? null : 1,
    max_video_quality: individual ? null : 'uhd',
    max_audio_quality: individual ? null : 'lossless',
    favorites_permanent: individual ? null : false,
  }
  if (individual) values.game_launchers_enabled = false
  for (const [name, , period] of RATE_LIMITS) {
    values[name + '_limit'] = null
    values[name + '_period_minutes'] = individual ? null : period
  }
  return values
}

// Only write settings owned by this form. In particular a reset must leave
// access schedules and remote access untouched.
export function editableOverrides(data) {
  return Object.fromEntries(
    Object.keys(permissionDefaults(true))
      .filter((key) => Object.hasOwn(data, key))
      .map((key) => [key, data[key]]),
  )
}

export function groupFields(data = {}) {
  const fields = { name: '', description: '', is_active: true, ...permissionDefaults() }
  for (const key of Object.keys(fields)) if (Object.hasOwn(data, key)) fields[key] = data[key]
  return fields
}
