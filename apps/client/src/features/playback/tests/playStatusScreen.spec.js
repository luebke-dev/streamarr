import { mount } from '@vue/test-utils'
import { createI18n } from 'vue-i18n'
import { expect, it } from 'vitest'
import de from 'src/i18n/de-DE'
import PlayStatusScreen from '../PlayStatusScreen.vue'

const screen = (props) =>
  mount(PlayStatusScreen, {
    props: { contentType: 'movie', contentInfo: { title: 'Test' }, ...props },
    global: {
      plugins: [createI18n({ legacy: false, locale: 'de-DE', messages: { 'de-DE': de } })],
      stubs: {
        QIcon: true,
        QLinearProgress: true,
        PosterFallback: true,
        QBtn: { props: ['label'], template: '<button>{{ label }}</button>' },
      },
    },
  })

it.each([
  [true, 'Trotzdem laden'],
  [false, 'Trotzdem abspielen'],
])('shows one explicit CAM decision for download=%s', async (download, label) => {
  const view = screen({ status: 'confirm_quality', qualityWarning: { kind: 'cam', download } })
  expect(view.get('[role="alert"]').text()).toContain('Kinoaufnahme (CAM)')
  expect(view.find('.transfer').exists()).toBe(false)
  expect(view.emitted('accept-quality')).toBeUndefined()
  const [accept, cancel] = view.findAll('.actions button')
  expect(accept.text()).toBe(label)
  await cancel.trigger('click')
  expect(view.emitted('back')).toHaveLength(1)
  expect(view.emitted('accept-quality')).toBeUndefined()
  await accept.trigger('click')
  expect(view.emitted('accept-quality')).toHaveLength(1)
  view.unmount()
})

it('keeps phase percentages separate from transfer speed and omits invented progress', async () => {
  const view = screen({
    status: 'downloading',
    contentType: 'episode',
    contentInfo: { show_title: 'Show', title: 'Episode', season_number: 2, episode_number: 4 },
    downloadPhase: 'downloading',
    downloadSpeed: 1230000,
    downloadProgress: 92.15,
  })
  expect(view.text()).toContain('S02E04')
  expect(view.get('.speed').text()).toBeTruthy()
  await view.setProps({ downloadPhase: 'extracting', downloadProgress: 71 })
  expect(view.get('.step').text()).toContain('Entpacken')
  expect(view.get('.percent').text()).toContain('71')
  expect(view.find('.speed').exists()).toBe(false)
  await view.setProps({ downloadPhase: 'verifying', downloadProgress: null })
  expect(view.find('.percent').exists()).toBe(false)
  await view.setProps({ downloadPhase: 'paused' })
  expect(view.find('.foot').exists()).toBe(false)
  await view.setProps({ status: 'no-release' })
  expect(view.get('[role="alert"]').text()).toContain('Kein passendes Release')
  await view.get('.actions button').trigger('click')
  expect(view.emitted('retry')).toHaveLength(1)
  view.unmount()
})

it('keeps the game visible from runner setup to the first frame and on connection errors', async () => {
  const view = screen({
    contentType: 'game',
    contentInfo: { title: 'Game' },
    loading: true,
    preparingRunner: true,
  })
  expect(view.get('.step').text()).toBe('Spielumgebung wird vorbereitet')
  expect(view.get('.foot').text()).toContain('beim ersten Start')
  await view.setProps({ preparingRunner: false, status: 'connecting' })
  expect(view.get('.step').text()).toBe('Verbindung zum Spiel wird hergestellt')
  expect(view.find('.foot').exists()).toBe(false)
  await view.setProps({ status: 'waiting-for-frame' })
  expect(view.get('.step').text()).toBe('Warten auf das erste Bild')
  await view.setProps({ loading: false, status: 'error', errorMessage: 'Offline' })
  expect(view.get('h1').text()).toBe('Game')
  expect(view.get('[role="alert"]').text()).toContain('Offline')
  await view.get('.actions button').trigger('click')
  expect(view.emitted('retry')).toHaveLength(1)
  view.unmount()
})

it('distinguishes a missing acknowledgement from an accepted transfer', () => {
  const view = screen({
    status: 'downloading',
    downloadPhase: 'retrying_submission',
    downloadProgress: 0,
    downloadSpeed: 12345,
  })
  expect(view.get('.step').text()).toContain('noch nicht bestätigt')
  expect(view.text()).not.toContain('0 %')
  expect(view.text()).not.toContain('/s')
})

it('explains an indexer refusal without promising an automatic retry', () => {
  const view = screen({
    status: 'downloading',
    downloadPhase: 'indexer_denied',
    downloadProgress: 0,
    downloadSpeed: 12345,
  })
  expect(view.get('.step').text()).toContain('Zugriff verweigert')
  expect(view.get('.foot').text()).toContain('Server-Admin')
  expect(view.text()).not.toContain('automatisch')
  expect(view.text()).not.toContain('0 %')
  expect(view.find('q-linear-progress-stub').exists()).toBe(false)
  view.unmount()
})
