import { afterEach, describe, expect, it, vi } from 'vitest'
import appConfig from '../../quasar.config.js'
import index from '../../index.html?raw'

describe('Media origins in packaged players', () => {
  afterEach(() => vi.unstubAllEnvs())

  it.each([
    ['web', false, ''],
    ['linux', false, ' https: http:'],
    ['android', true, ' https: http:'],
    ['ios', true, ' https:'],
  ])(
    'allows server audio and video only for the configured %s build',
    (targetName, capacitor, allowed) => {
      vi.stubEnv('TAURI_ENV_PLATFORM', targetName === 'linux' ? 'linux' : '')
      const { htmlVariables } = appConfig({ targetName, mode: { capacitor } })
      const html = index.replace('<%= mediaServers %>', htmlVariables.mediaServers)
      expect(html.match(/media-src [^;]+;/)?.[0]).toBe("media-src 'self' blob:" + allowed + ';')
    },
  )
})
