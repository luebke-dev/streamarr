const assert = require('node:assert/strict')

const buttons = { A: 0, B: 1, X: 2, Y: 3, LB: 4, RB: 5, menu: 9, down: 13, left: 14, right: 15 }

// Advance by reads, not wall time. This covers both idle discovery and the
// connected polling interval, even on a slow runner.
async function press(page, name) {
  const button = buttons[name]
  assert.ok(Number.isInteger(button))
  await page.evaluate(index => new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('Controller was not polled')), 4000)
    const pad = {index: 0, mapping: 'standard', buttons: [], axes: [0, 0]}
    let frame = 0
    Object.defineProperty(navigator, 'getGamepads', {
      configurable: true,
      value: () => {
        pad.buttons[index] = {pressed: frame === 1}
        if (frame++ === 3) {
          clearTimeout(timeout)
          resolve()
        }
        return [pad]
      },
    })
  }), button)
}

async function disconnect(page) {
  await page.evaluate(() => Object.defineProperty(navigator, 'getGamepads', {
    configurable: true, value: () => [],
  }))
  await page.keyboard.press('Escape')
  await page.locator('[data-tv-focus]').waitFor({state: 'detached'})
  await page.locator('.controller-hints').waitFor({state: 'detached'})
}

async function checkPadFocus(page, move = false) {
  await page.locator('[data-tv-shell]').first().waitFor()
  await press(page, 'down')
  const focus = page.locator('[data-tv-focus]:visible').first()
  await focus.waitFor()
  if (move) {
    const prior = await focus.elementHandle()
    await press(page, 'right')
    await page.waitForFunction(el => !el.hasAttribute('data-tv-focus'), prior)
    await focus.waitFor()
  }
  assert.equal(await page.locator('body.tv-mode').count(), 0)
  assert.equal(await focus.evaluate(el => getComputedStyle(el).outlineStyle), 'solid')
  await disconnect(page)
}

async function checkControllerPages(page, enlarged) {
  const base = new URL(page.url()).origin
  const hints = page.locator('.controller-hints')
  const keyboard = page.locator('[data-tv-keyboard]')
  const links = page.locator('.library-nav a')
  const tabs = await links.evaluateAll(items => items.map(item => item.pathname))
  assert.ok(tabs.length > 1)
  assert.equal(tabs[0], '/')
  for (const tab of [...tabs.slice(1), '/']) {
    await press(page, 'RB')
    await page.waitForURL(base + tab)
    await hints.getByText('LB / RB', {exact:true}).waitFor()
  }
  await press(page, 'LB')
  await page.waitForURL(base + tabs.at(-1))
  await press(page, 'RB')
  await page.waitForURL(base + '/')
  await press(page, 'menu')
  await page.locator('.lists-dialog [data-tv-focus]').waitFor()
  await press(page, 'LB')
  await press(page, 'B')
  await page.locator('.lists-dialog').waitFor({state:'detached'})
  assert.equal(page.url(), base + '/')

  await press(page, 'Y')
  await keyboard.locator('[data-tv-default][data-tv-focus]').waitFor()
  for (const key of ['A', 'Y', 'right', 'A']) await press(page, key)
  assert.equal(await keyboard.locator('input').inputValue(), 'aB')
  await press(page, 'X')
  assert.equal(await keyboard.locator('input').inputValue(), 'a')
  await press(page, 'B')
  await keyboard.waitFor({state:'detached'})

  // Editing stays local. Neither profile data nor playback preferences may change.
  await page.locator('.stream-toolbar .account-button').click()
  await page.locator('.account-menu a[href*="section=profile"]').click()
  const field = page.locator('.profile-form .q-input input').first()
  await field.click()
  await hints.waitFor({state:'detached'})
  const original = await field.inputValue()
  await press(page, 'A')
  await keyboard.waitFor()
  await press(page, 'A')
  await press(page, 'B')
  await keyboard.waitFor({state:'detached'})
  assert.equal(await field.inputValue(), original)
  await page.locator('.account-menu a[href*="section=playback"]').click()
  const slider = page.getByRole('slider').first()
  await slider.waitFor()
  await page.keyboard.press('Escape')
  await slider.focus()
  const initial = Number(await slider.getAttribute('aria-valuenow'))
  const step = initial > 0 ? -1 : 1
  await press(page, 'A')
  await page.locator('[role="slider"][data-tv-adjusting]').waitFor()
  await press(page, step > 0 ? 'right' : 'left')
  assert.equal(Number(await slider.getAttribute('aria-valuenow')), initial + step)
  await press(page, step > 0 ? 'left' : 'right')
  await press(page, 'B')
  assert.equal(await slider.getAttribute('data-tv-adjusting'), null)
  assert.equal(Number(await slider.getAttribute('aria-valuenow')), initial)
  assert.equal(await page.locator('body.tv-mode').count(), Number(enlarged))
  await disconnect(page)
  await page.locator('.library-nav a[href="/"]').click()
  await page.waitForURL(base + '/')
}

module.exports = { checkControllerPages, checkPadFocus }
