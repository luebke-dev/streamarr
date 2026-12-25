import { shallowRef } from 'vue'
import { navigationRoot, selectFilter, textField } from './tvNavigation'

function bindings(scope, target) {
  if (scope.querySelector('[data-tv-keyboard]')) {
    return [
      ['A', 'common.select'],
      ['B', 'common.cancel'],
      ['X', 'couch.erase'],
      ['Y', 'couch.case'],
      ['☰', 'common.confirm'],
    ]
  }
  if (target?.matches?.('[data-tv-adjusting]')) {
    return [
      ['← →', 'couch.step'],
      ['A / B', 'couch.finish'],
      ['LB / RB', 'couch.jump'],
    ]
  }
  const main = scope === document ? document.querySelector('.stream-toolbar') : null
  if (
    scope === document &&
    document.querySelector(
      '.play-page:not(.mini-video) .native-playback, .play-page:not(.mini-video) .player-wrapper',
    )
  ) {
    return [
      ['A', 'common.select'],
      ['B', 'couch.back'],
      ['X', 'couch.togglePlay'],
      ['LB / RB', 'couch.seek'],
    ]
  }
  const action = target?.matches?.('[role="slider"]')
    ? 'couch.adjust'
    : textField(target)
      ? 'couch.keyboard'
      : 'common.select'
  const result = [['A', action]]
  if (!main?.querySelector('a[aria-current="page"][href="/"]')) result.push(['B', 'couch.back'])
  if (selectFilter(target)) result.push(['X', 'couch.keyboard'])
  else if (target?.matches?.('[data-tv-play],.hero-btn-primary')) result.push(['X', 'common.play'])
  if (main) {
    result.push(['Y', 'common.search'])
    if (main.closest('[data-tv-libraries]')) result.push(['LB / RB', 'drawer.libraries'])
    if (main.querySelector('.lists-link')) result.push(['☰', 'drawer.myLists'])
  } else if (
    document.querySelector('.admin-shell') &&
    !scope.matches?.('.q-dialog__inner,.q-menu')
  ) {
    result.push(['☰', 'drawer.menu'])
  }
  return result
}

// Only real pad actions wake the overlay. Keyboard, touch and mouse share the
// same focus engine without showing gamepad labels.
export function controllerHints() {
  const state = shallowRef(null)
  let timer
  function hide() {
    if (!timer) return
    clearTimeout(timer)
    timer = null
    state.value = null
  }
  function wake() {
    clearTimeout(timer)
    timer = setTimeout(hide, 4000)
  }
  function update(current) {
    if (!timer) return
    const scope = navigationRoot()
    const target =
      current?.isConnected && scope.contains(current) ? current : document.activeElement
    const top = target?.getBoundingClientRect?.().bottom > window.innerHeight - 80
    state.value = { top, keys: bindings(scope, target) }
  }
  return { state, wake, update, hide }
}
