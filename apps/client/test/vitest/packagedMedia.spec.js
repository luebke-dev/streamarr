import { afterEach, describe, expect, it, vi } from 'vitest'
import appConfig from '../../quasar.config.js'
import index from '../../index.html?raw'
import tauri from '../../src-tauri/tauri.conf.json'
import networkSecurity from '../../native/android/shell/network_security_config.xml?raw'

describe('Media origins in packaged players', () => {
  afterEach(() => vi.unstubAllEnvs())

  it('trusts Android system and user CAs for HTTPS on every server without allowing HTTP', () => {
    const config = new DOMParser().parseFromString(networkSecurity, 'application/xml')
    const base = config.querySelector('base-config')
    expect(base.getAttribute('cleartextTrafficPermitted')).toBe('false')
    expect(config.querySelector('[cleartextTrafficPermitted="true"]')).toBeNull()
    expect(config.querySelector('domain-config')).toBeNull()
    expect(
      Array.from(base.querySelectorAll('trust-anchors certificates'), (cert) =>
        cert.getAttribute('src'),
      ).sort(),
    ).toEqual(['system', 'user'])
  })

  it('lets Video.js read locally converted captions in the webview and web player', () => {
    // Managed captions are loaded by XHR from a blob URL after conversion to WebVTT.
    for (const policy of [tauri.app.security.csp, index]) {
      const connections = policy.match(/connect-src [^;]+;/)?.[0]
      expect(connections).toMatch(/ blob:[ ;]/)
      expect(connections).not.toMatch(/ (?:data:|\*)[ ;]/)
    }
  })

  it.each([
    ['web', false, ''],
    ['linux', false, ' https:'],
    ['android', true, ' https:'],
    ['ios', true, ' https:'],
  ])(
    'allows server audio and video only for the configured %s build',
    (targetName, capacitor, allowed) => {
      vi.stubEnv('TAURI_ENV_PLATFORM', targetName === 'linux' ? 'linux' : '')
      const { htmlVariables } = appConfig({ targetName, mode: { capacitor } })
      const html = index
        .replace('<%= mediaServers %>', htmlVariables.mediaServers)
        .replace('<%= devConnections %>', htmlVariables.devConnections)
      if (targetName !== 'web') {
        expect(html.match(/connect-src [^;]+;/)?.[0]).not.toMatch(/ (http|ws):[ ;]/)
      }
      expect(html.match(/media-src [^;]+;/)?.[0]).toBe("media-src 'self' blob:" + allowed + ';')
    },
  )
})
