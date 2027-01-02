// Only run against a fresh, disposable local Compose project.
const { chromium, request, devices } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')
const { checkControllerPages, checkPadFocus } = require('./controller.cjs')
const { randomBytes } = require('node:crypto')
const assert = require('node:assert/strict')
const base = 'http://127.0.0.1:' + Number(process.env.FRONTEND_PORT || 3000)

async function checkIndexer(page) {
  await page.getByRole('button', { name: /Indexer hinzufügen|Add Indexer/i }).click()
  const form = page.locator('.indexer-editor')
  const fields = form.locator('.q-input input:visible:not([type=number])')
  for (const [index, value] of ['Test indexer', 'http://fixture-indexer:8080', 'fixture-only'].entries()) {
    await fields.nth(index).fill(value)
  }
  const caps = page.waitForResponse(r => r.url().includes('/api/indexers/caps'))
  await form.locator('button[type=submit]').click()
  assert.equal((await (await caps).json()).connected, true)
  await form.locator('.category-row').getByRole('checkbox').click()
  const created = page.waitForResponse(r => r.url().endsWith('/api/indexers') && r.request().method() === 'POST')
  await form.getByRole('button', { name: /Indexer erstellen|Create Indexer/i }).click()
  assert.ok((await created).ok())
  await form.waitFor({state:'hidden'})
  await page.getByText('Test indexer',{exact:true}).waitFor()
}

async function checkRuntimeConfiguration(page) {
  const provider = base + '/api/downloaders/internal/usenet'
  const dialog = page.locator('.downloader-dialog')
  const open = async configured => {
    await page.goto(base + '/admin/downloaders')
    const list = page.locator('.downloaders .clients')
    const services = list.locator('.service-entry')
    const labels = ['Streamarr Usenet', 'Streamarr Torrent', 'Streamarr YouTube']
    for (const label of labels) {
      await services.filter({hasText: label}).waitFor()
    }
    assert.equal(await list.count(), 1)
    assert.equal(await services.count(), labels.length)
    assert.equal(await list.locator('input[type=password]').count(), 0)
    const usenet = services.filter({hasText:'Streamarr Usenet'})
    await usenet.locator('.vpn-status').waitFor()
    await usenet.locator('.downloader-activity .job-stats').waitFor()
    const response = page.waitForResponse(r => r.url() === provider && r.request().method() === 'GET')
    if (configured) {
      await usenet.getByRole('button', {name:/Actions|Aktionen/i}).click()
      await page.locator('.service-menu').getByText(/^(Edit|Bearbeiten)$/i).click()
    } else {
      await usenet.getByRole('button', {name:/Edit|Bearbeiten/i}).click()
    }
    const result = await response
    assert.equal(result.status(), 200)
    const settings = await result.json()
    assert.equal(Boolean(settings), configured)
    if (settings) assert.ok(!('password' in settings))
    await dialog.waitFor()
    assert.equal(await dialog.locator('form').count(), 1)
    assert.equal(await dialog.locator('.downloader-activity,.vpn-status').count(), 0)
    const section = dialog.locator('.provider')
    if (configured) await section.locator('.q-item').first().click()
    const form = section.locator('.provider-form')
    await form.locator('.advanced .q-item').click()
    return form
  }
  const save = async () => {
    const response = page.waitForResponse(r => r.url() === provider && r.request().method() === 'PUT')
    await dialog.locator('button[type=submit]').click()
    const result = await response
    assert.equal(result.status(), 200)
    const body = await result.json()
    assert.ok(!('password' in body))
    await dialog.waitFor({state:'hidden'})
    return body
  }
  let form = await open(false)
  await form.locator('input[placeholder="news.example.org"]').fill('news.invalid')
  await form.locator('input[type=text]').last().fill('fixture')
  await form.locator('input[type=password]').fill(randomBytes(18).toString('hex'))
  await form.locator('.q-expansion-item input[type=number]').first().fill('3')
  await form.locator('.q-expansion-item input[type=number]').last().fill('2')
  const unpack = form.locator('.q-expansion-item .q-toggle')
  if ((await unpack.getAttribute('aria-checked')) !== 'true') await unpack.click()
  const configured = await save()
  assert.equal(configured.direct_unpack, true)
  assert.equal(configured.max_concurrent_jobs, 2)
  form = await open(true)
  assert.equal(await form.locator('input[type=password]').inputValue(), '')
  assert.equal(await form.locator('.q-expansion-item input[type=number]').first().inputValue(), '3')
  await form.locator('.q-expansion-item input[type=number]').first().fill('4')
  assert.equal((await save()).pipeline_requests, 4)

  const endpoint = base + '/api/computing/hosts'
  const requests = []
  const track = request => requests.push(new URL(request.url()).pathname)
  page.on('request', track)
  const inventory = page.waitForResponse(r => r.url() === base + '/api/game-runtimes/inventory')
  const listing = page.waitForResponse(r => r.url() === endpoint)
  await page.goto(base + '/admin/coordinator')
  const hosts = await (await listing).json()
  assert.equal(hosts.length, 1)
  assert.equal(hosts[0].builtin, true)
  assert.ok(['files', 'analysis', 'video'].every(role => hosts[0].capabilities.roles.includes(role)))
  assert.ok(!('sealed' in hosts[0]) && !('secret' in hosts[0]))
  const settings = page.locator('.host-form')
  await settings.locator('.gpu-policy input[type=number]').fill('2')
  await settings.locator('.host-transcoding .q-item').first().click()
  await settings.locator('input[name=thread_count]').fill('2')
  const saved = page.waitForResponse(r => r.url() === endpoint + '/default' && r.request().method() === 'PUT')
  await settings.locator('button[type=submit]').click()
  const updatedHost = await (await saved).json()
  assert.equal(updatedHost.max_transcodes, 2)
  assert.equal(updatedHost.transcoding.thread_count, 2)
  assert.equal(updatedHost.transcoding.default_crf, null)
  assert.equal((await inventory).status(), 200)
  const runner = await (await inventory).json()
  assert.equal(runner.runtime_available, false)
  assert.equal(runner.settings.turn_password_set, false)
  await page.locator('.inventory [data-section="hostDefaults"]').click()
  // A fresh database can share a test Coordinator with an earlier run.
  const hostname = runner.settings.hostname === 'Test runner' ? 'Second test runner' : 'Test runner'
  await page.locator('.runner-form input[maxlength="80"]').fill(hostname)
  const [updated] = await Promise.all([
    page.waitForResponse(r => r.url() === base + '/api/game-runtimes/settings' &&
      r.request().method() === 'PUT'),
    page.locator('.runner-form button[type=submit]').click(),
  ])
  assert.equal(updated.status(), 200)
  assert.equal((await updated.json()).hostname, hostname)
  await page.locator('.runner-form').waitFor({ state: 'hidden' })
  assert.ok(!requests.includes('/api/game-runtimes'))
  assert.ok(!requests.includes('/api/coordinator/inactivity'))
  requests.length = 0
  await page.goto(base + '/admin/libraries/games?section=runners')
  const viewport = page.viewportSize()
  try {
    const table = page.locator('.profile-list')
    const actions = table.locator('.runner-actions').first()
    await actions.waitFor()
    // Exercise the longest supported labels without changing a real profile.
    await table.locator('.profile').first().evaluate(row => {
      row.querySelector('.runner-name').textContent = 'W'.repeat(64)
      row.querySelector('.runtime-image').textContent = 'x'.repeat(255)
    })
    for (const width of [320, 1371, 1440]) {
      await page.setViewportSize({ width, height: 720 })
      // Quasar opens or closes the drawer when crossing the desktop breakpoint.
      await page.waitForFunction(expected => {
        const table = document.querySelector('.profile-list')
        return innerWidth === expected && table?.clientWidth > 0 &&
          table.scrollWidth <= table.clientWidth + 1 &&
          table.querySelector('.runner-actions')?.getBoundingClientRect().right <= innerWidth
      }, width)
      assert.equal(await actions.locator(':scope > button').count(), 2)
    }
    assert.ok(requests.includes('/api/game-runtimes'))
    assert.ok(!requests.includes('/api/computing/hosts'))
    assert.ok(!requests.includes('/api/game-runtimes/inventory'))
    assert.ok(!requests.includes('/api/coordinator/inactivity'))
  } finally {
    page.off('request', track)
    await page.setViewportSize(viewport)
  }
  console.log('Private downloaders, runner configuration and mobile profiles passed')
}

async function setCouchMode(page, enlarged) {
  await page.locator('.stream-toolbar .account-button').click()
  await page.locator('.account-menu a[href*="section=appearance"]').click()
  const scale = page.locator('.device-scale').getByRole('switch')
  assert.equal(await scale.getAttribute('aria-checked'), String(!enlarged))
  await scale.click()
  const mode = page.locator('body.tv-mode')
  await mode.waitFor({state: enlarged ? 'attached' : 'detached'})
  await page.reload()
  await scale.waitFor()
  assert.equal(await scale.getAttribute('aria-checked'), String(enlarged))
  assert.equal(await mode.count(), Number(enlarged))
  await page.locator('.library-nav a[href="/"]').click()
  await page.waitForURL(base + '/')
}

async function checkController(page) {
  await checkPadFocus(page)
  await page.goto(base + '/')
  const lists = page.locator('.library-nav .lists-link')
  const shell = page.locator('[data-tv-shell]')
  await lists.waitFor()
  assert.equal(await page.locator('.stream-toolbar .mdi-sofa-outline, .stream-toolbar .mdi-sofa').count(), 0)
  assert.equal(await shell.locator('.q-drawer,.q-drawer__opener,.mdi-menu').count(), 0)
  await checkPadFocus(page, true)
  await checkControllerPages(page, false)
  await page.keyboard.press('ContextMenu')
  await page.locator('.lists-dialog [data-tv-focus]').waitFor()
  await page.keyboard.press('Escape')
  await page.locator('.lists-dialog').waitFor({state:'detached'})
  await setCouchMode(page, true)
  assert.equal(await shell.locator('.q-drawer,.q-drawer__opener,.mdi-menu').count(), 0)
  await lists.click()
  await page.locator('.lists-dialog button:has(.mdi-close)').click()
  await page.locator('.lists-dialog').waitFor({state:'detached'})
  await checkControllerPages(page, true)
  await setCouchMode(page, false)
  await page.context().setOffline(true)
  assert.equal(await page.evaluate(() => navigator.onLine), false)
  await page.context().setOffline(false)
  const auth = page.waitForResponse(r => new URL(r.url()).pathname === '/api/auth/status')
  await page.reload()
  assert.equal((await (await auth).json()).authenticated, true)
  const home = page.locator('.library-nav a[href="/"]')
  await home.waitFor()
  assert.equal(await home.getAttribute('aria-current'), 'page')
  assert.notEqual(await home.innerText(), await page.locator('.stream-toolbar .page-title').innerText())
  const movies = page.locator('.library-nav a[href="/movies"]')
  await movies.waitFor()
  const libraryOrder = () => page.locator('.library-nav a').evaluateAll(links => links.map(link => link.pathname))
  const before = await libraryOrder()
  await movies.click()
  await page.waitForURL(base + '/movies')
  await page.locator('.library-nav a[href="/movies"][aria-current="page"]').waitFor()
  assert.deepEqual(await libraryOrder(), before)
  await home.click()
  await page.waitForURL(base + '/')
  assert.deepEqual(await libraryOrder(), before)
}

async function checkMobileHistory(page) {
  await page.setViewportSize({ width: 393, height: 852 })
  const library = page.locator('.mobile-nav__item').last()
  const sheet = page.locator('.mobile-sheet')
  await library.click()
  await sheet.waitFor({ state: 'visible' })
  assert.equal(await sheet.locator('a[href="/history"]').count(), 0)
  await page.keyboard.press('Escape')
  await sheet.waitFor({ state: 'detached' })
  // Both the home and history toolbars must lead back to the account overview.
  for (let attempt = 0; attempt < 2; attempt++) {
    await page.locator('.stream-toolbar .account-button').click()
    await page.waitForURL(base + '/settings')
    const history = page.locator('.account-menu a[href="/history"]')
    const title = await history.locator('span').innerText()
    await history.click()
    await page.waitForURL(base + '/history')
    await page.locator('.history-tools').waitFor()
    assert.equal(await page.locator('.stream-toolbar h1.page-title').innerText(), title)
    assert.notEqual(await library.getAttribute('aria-current'), 'page')
  }
}

async function checkMobileFooter(page) {
  // Mobile Firefox can report more layout height than is actually visible.
  const bar = page.locator('.mobile-nav__bar')
  await bar.waitFor()
  const area = page.locator('.main-shell.q-layout-container > .absolute-full > .scroll')
  const spacer = await page.addStyleTag({content: '.main-pages { min-height: 200vh }'})
  const visible = await page.evaluate(() => {
    const height = Math.floor(window.visualViewport.height * 0.75)
    Object.defineProperty(window.visualViewport, 'height', {configurable: true, value: height})
    window.visualViewport.dispatchEvent(new Event('resize'))
    return height
  })
  try {
    await page.waitForFunction(height => {
      const rect = document.querySelector('.mobile-nav__bar')?.getBoundingClientRect()
      return rect && Math.abs(rect.bottom - height) < 1
    }, visible)
    for (const top of [240, 0]) {
      await area.evaluate((el, y) => el.scrollTo(0, y), top)
      assert.equal(await area.evaluate(el => el.scrollTop), top)
      assert.equal(await page.evaluate(() => window.scrollY), 0)
      const buttons = await bar.locator('button').evaluateAll(items => items.map(button => {
        const {left, top, width, height} = button.getBoundingClientRect()
        return button.contains(document.elementFromPoint(left + width / 2, top + height / 2))
      }))
      assert.deepEqual(buttons, [true, true, true])
    }
  } finally {
    await spacer.evaluate(el => el.remove())
    await page.evaluate(() => {
      delete window.visualViewport.height
      window.visualViewport.dispatchEvent(new Event('resize'))
    })
  }
}

async function checkRemotePlayback(page, email, password, title) {
  // A second context must sign in as a separate device with its own socket.
  const phone = await page.context().browser().newPage({
    ...devices['Pixel 5'], locale: 'en-US', viewport: { width: 412, height: 906 },
  })
  try {
    await phone.route('**/*', route => route.request().url().startsWith(base+'/') ? route.continue() : route.abort())
    await phone.goto(base)
    await phone.locator('input[autocomplete="username"]').fill(email)
    await phone.locator('input[type=password]').fill(password)
    await phone.locator('button[type=submit]').first().click()
    const [discovery] = await Promise.all([
      phone.waitForResponse(r => new URL(r.url()).pathname === '/api/cast/discover'),
      phone.getByRole('button', { name: /^(Remote Control|Fernsteuerung)$/i }).click(),
    ])
    assert.equal(discovery.status(), 200)
    await phone.locator('.q-menu .q-item').filter({ hasText: title }).click()
    const mini = phone.locator('.audio-player .mini')
    await mini.getByRole('button', { name: /^(Pause|Pausieren)$/ }).click()
    await page.waitForFunction(() => document.querySelector('.player-wrapper video')?.paused)
    const time = await page.locator('.player-wrapper video').evaluate(v => v.currentTime)
    await mini.getByRole('button', { name: /^(Play|Abspielen)$/ }).click()
    await page.waitForFunction(before => {
      const video = document.querySelector('.player-wrapper video')
      return video && !video.paused && video.currentTime > before + 0.25
    }, time)
    console.log('Second device paused and resumed playback in the original player')
    await checkMobileFooter(phone)
  } finally { await phone.close() }
}

// Activate music after the movie scan. Setup shows only five recent items.
async function checkMusic(page, email, password) {
  const other = await request.newContext({ baseURL: base + '/api/', maxRedirects: 0 })
  try {
    const auth = await other.post('auth/local/login', { data: { email, password } })
    assert.ok(auth.ok())
    const headers = { Authorization: 'Bearer ' + (await auth.json()).access_token }
    const activation = await other.put('libraries/music/config', {
      headers, data: { enable_library: true, enable_on_demand_downloads: false },
    })
    assert.ok(activation.ok())
    const libraries = await (await other.get('libraries', { headers })).json()
    const library = (libraries.items || libraries).find(lib => lib.type === 'MUSIC')
    const scan = await other.post('libraries/' + library.guid + '/scan', { headers, data: {} })
    assert.ok(scan.ok())
    const tracks = await listenToMix(page)
    // An independent sign-in should recover the precise queue via the API.
    const snapshot = await other.get('music/queue/' + tracks[1].guid, { headers })
    assert.ok(snapshot.ok())
    const queue = await snapshot.json()
    assert.equal(queue.index, 1)
    assert.deepEqual(queue.tracks.map(row => row.guid), tracks.map(row => row.guid))
    console.log('Music scan, mix, local preload, automatic advance, history and queue passed')
  } finally { await other.dispose() }
}

// Uses the two generated FLAC signals on a fresh instance. Never log signed URLs.
async function listenToMix(page) {
  await page.goto(base + '/music')
  const [mix] = await Promise.all([
    page.waitForResponse(r => new URL(r.url()).pathname === '/api/music/mixes'),
    page.locator('.music-mix').first().click(),
  ])
  assert.equal(mix.status(), 200)
  const { tracks } = await mix.json()
  assert.deepEqual(tracks.map(track => track.title).sort(), ['Signal 1', 'Signal 2'])
  assert.ok(tracks.every(track => track.extra_data.replay_gain?.track_db === -6))
  const mini = page.locator('.audio-player .mini')
  const file = page.waitForResponse(r => new URL(r.url()).pathname === '/api/stream/audio/file')
  const preload = page.waitForRequest(r =>
    new URL(r.url()).pathname === '/api/play/' + tracks[1].guid)
  const completion = page.waitForResponse(r => {
    if (new URL(r.url()).pathname !== '/api/viewing-history' || r.request().method() !== 'POST') return false
    const saved = r.request().postDataJSON()
    return saved.song_guid === tracks[0].guid && saved.progress_seconds >= 7
  })
  await page.locator('.mix-dialog').getByRole('button', { name: /^(Anhören|Listen)$/i }).click()
  assert.ok([200, 206].includes((await file).status()))
  await mini.getByText(tracks[0].title, { exact: true }).first().waitFor()
  assert.equal(new URL((await preload).url()).searchParams.get('local_only'), 'true')
  await mini.getByText(tracks[1].title, { exact: true }).first().waitFor()
  assert.ok((await completion).ok())
  await mini.getByRole('button', { name: /^(Pause|Pausieren)$/ }).click()
  return tracks
}

// Register all listeners before navigation, including requests loaded in parallel.
async function checkAcquisition(page, action, ...endpoints) {
  const replies = endpoints.map(endpoint => page.waitForResponse(response =>
    new URL(response.url()).pathname === '/api/acquisition/' + endpoint &&
    response.request().method() === 'GET'))
  const results = await Promise.all([...replies, action()])
  return Promise.all(endpoints.map((endpoint, i) => {
    const response = results[i]
    assert.equal(response.status(), 200, endpoint)
    assert.match(response.headers()['content-type'], /application\/json/)
    return response.json()
  }))
}

async function checkFileHistory(page) {
  const guid = new URL(page.url()).pathname.split('/').at(-1)
  const endpoint = 'item/' + guid + '/history'
  await page.locator('.detail-actions').getByRole('button', { name: /^(Weitere Aktionen|More actions)$/i }).click()
  const [history] = await checkAcquisition(page,
    () => page.locator('.q-menu').getByText(/^(Dateiverlauf|File history)$/i).click(), endpoint)
  assert.ok(Array.isArray(history.items))
  const dialog = page.locator('.file-history')
  const [copies] = await checkAcquisition(page,
    () => dialog.getByRole('tab', { name: /^(Wiederherstellbar|Restorable)/i }).click(), endpoint)
  assert.equal(copies.total, history.restorable)
  assert.equal(copies.total, 0, 'A first scan cannot have replaced a file')
  await dialog.getByRole('button', { name: /^(Schließen|Close)$/i }).click()
  await dialog.waitFor({ state: 'detached' })
}

async function checkMissingFavorites(page) {
  const [response] = await Promise.all([
    page.waitForResponse(r => new URL(r.url()).pathname === '/api/search/' &&
      r.request().method() === 'POST' && r.request().postDataJSON().availability === 'missing_favorites'),
    page.goto(base + '/search?availability=missing_favorites'),
  ])
  assert.equal(response.status(), 200)
  assert.deepEqual((await response.json()).hits, [], 'A fresh account has no favorites')
  await page.locator('.active-filter-strip').getByText(/Favoriten mit fehlenden Dateien|Favorites with missing files/i).waitFor()
}

async function checkFirstPlayback(page, email, password) {
  const scan = page.url()
  const open = async (title) => {
    await page.locator('.scan-panel a[href^="/media/"]').filter({ hasText: title }).click({ timeout: 60000 })
    await page.waitForURL(url => url.pathname.startsWith('/media/'))
    if (title === 'Motion Study') await checkFileHistory(page)
    await page.locator('.detail-actions button[data-tv-default]').first().click()
  }
  const [file] = await Promise.all([
    page.waitForResponse(r => new URL(r.url()).pathname === '/api/stream/file', { timeout: 90000 }),
    open('Motion Study'),
  ])
  assert.ok([200, 206].includes(file.status()))
  assert.match(file.headers()['content-type'], /^video\/webm/)
  // Chromium can require a second user gesture after a slow first media
  // probe. Use the same control a viewer would use, keeping autoplay policy on.
  const player = page.locator('.player-wrapper')
  const video = player.locator('video')
  const controls = player.locator('.custom-controls-overlay')
  const play = controls.getByRole('button', { name: /^(Abspielen|Play)$/ })
  const pause = controls.getByRole('button', { name: /^(Pausieren|Pause)$/ })
  const playing = async (after) => page.waitForFunction(position => {
    const v = document.querySelector('.player-wrapper video')
    return v && !v.paused && v.readyState >= 2 && v.currentTime > position &&
      v.videoWidth === 320 && v.videoHeight === 180 &&
      Math.abs(v.duration - 63) < 1 && v.getVideoPlaybackQuality().totalVideoFrames > 0
  }, after)
  try {
    await page.waitForFunction(() => document.querySelector('.player-wrapper video')?.readyState >= 2)
    if (await video.evaluate(v => v.paused)) {
      await controls.hover()
      await play.click()
    }
    await playing(1)
    await controls.hover()
    await pause.click()
    await play.waitFor()
    const position = await video.evaluate(v => v.paused ? v.currentTime : null)
    assert.ok(position > 0)
    await play.click()
    await playing(position + 0.25)
    await checkRemotePlayback(page, email, password, 'Motion Study')
  } catch (error) {
    // Keep signed media URLs out of public CI logs.
    console.error('First playback state', await video.evaluateAll(elements => elements.map(v => ({
      paused: v.paused, ready: v.readyState, network: v.networkState, code: v.error?.code,
      size: [v.videoWidth, v.videoHeight], time: v.currentTime, duration: v.duration,
      frames: v.getVideoPlaybackQuality().totalVideoFrames,
    }))))
    throw error
  }
  console.log('Direct Play decoded the generated WebM in Chromium')
  await page.goto(scan)
  await open('Damaged Clip')
  await page.getByText(/konnte die Datei nicht prüfen|could not inspect the file/i).waitFor({ timeout: 30000 })
  await page.goto(scan)
  await page.getByText('Motion Study', { exact: false }).first().waitFor()
}

async function checkEmptyScan(page, folder) {
  const empty = page.locator('.library-empty')
  await empty.getByText(folder, { exact: true }).waitFor({ timeout: 60000 })
  const initial = page.url()
  await empty.getByRole('button', { name: /Erneut scannen|Scan again/i }).click()
  await page.waitForURL(url => url.href !== initial && url.pathname.startsWith('/admin/tasks/scan/'))
  await empty.getByText(folder, { exact: true }).waitFor({ timeout: 60000 })
}

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH })
  const page = await browser.newPage({ locale: 'de-DE' })
  const password = randomBytes(24).toString('hex') + 'Aa1!'
  const email = 'setup@example.org'
  const key = process.env.STREAMARR_TEST_SETUP_KEY
  const next = () => page.getByRole('button', { name: /weiter|continue/i }).first().click()
  page.setDefaultTimeout(15000)
  try {
    // Keep an attached controller from driving this wizard during a desktop test.
    await page.addInitScript(() => Object.defineProperty(navigator, 'getGamepads', {
      configurable: true, value: () => [],
    }))
    await page.route('**/*', route => route.request().url().startsWith(base+'/') ? route.continue() : route.abort())
    assert.equal((await (await page.request.get(base+'/api/install/status')).json()).installed, false)
    assert.ok(key, 'Generate a setup key in the disposable backend first')
    assert.equal((await page.request.get(base+'/api/install/wizard')).status(), 403)
    const wizard = await (await page.request.get(base+'/api/install/wizard', {
      headers: { 'X-Streamarr-Setup-Key': key },
    })).json()
    const system = wizard.steps.find(step => step.id === 'system').details
    assert.ok(system.database && system.writable && system.space_available)
    assert.equal(system.gpu, system.graphics.devices.some(device => device.accessible))
    assert.ok(!('free_bytes' in system))
    let statusRequests = 0
    page.on('request', r => {
      if (new URL(r.url()).pathname === '/api/install/status') statusRequests++
    })
    await page.goto(base)
    await page.waitForURL('**/install')
    await page.locator('input[type=password]').fill(key)
    assert.equal(statusRequests, 1, 'Do not refetch status when redirecting to setup')
    await next()
    await page.locator('input[maxlength="100"]').waitFor()
    await checkPadFocus(page)
    await page.locator('input:visible').first().fill('Launch test')
    await next()
    await page.getByText(/Datenbank erreichbar|Database available/i).waitFor()
    await next()
    const inputs = page.locator('input:visible')
    for (const [i,value] of ['Install','Test',email,password,password].entries()) await inputs.nth(i).fill(value)
    await next()
    await page.getByRole('button',{name:/Konto erstellen und weiter|create account and continue/i}).click()
    // First-run setup signs the newly created administrator in automatically.
    await page.waitForURL(url => url.pathname === '/admin/setup')
    await page.reload()
    await checkPadFocus(page)
    const folder = process.env.LIBRARY_TEST_DIR || '/library/movies'
    await page.getByText('/library/movies', {exact:true}).click()
    const editor = page.locator('.library-editor')
    const root = editor.locator('input[type=text]')
    assert.equal(await root.inputValue(), '/library/movies')
    await root.fill(folder)
    const toggle = editor.locator('.q-toggle')
    if (await toggle.getAttribute('aria-checked') !== 'true') await toggle.click()
    const save = page.waitForResponse(r => r.url().endsWith('/api/libraries/movies/config') && r.request().method() === 'PUT')
    await editor.locator('button[type=submit]').click()
    assert.ok((await save).ok())
    await editor.waitFor({state:'hidden'})
    assert.equal(new URL(page.url()).pathname, '/admin/setup')
    await page.getByText(folder,{exact:true}).first().waitFor()
    for (const step of ['metadata', 'playback', 'extensions', 'network', 'link', 'finish']) {
      const discovery = step === 'extensions' && page.waitForResponse(r => r.url().endsWith('/api/downloaders/internal'))
      const saved = step === 'link' && page.waitForResponse(r =>
        r.url().endsWith('/api/settings/system') && r.request().method() === 'PUT')
      await page.getByRole('link',{name:/^(weiter|continue)$/i}).click()
      await page.waitForURL('**/admin/setup?step=' + step)
      const current = page.locator('.setup-grid nav [aria-current]:not([aria-current=false])')
      await current.locator('a[href$="step=' + step + '"]').waitFor()
      assert.equal(await current.count(), 1)
      if (step === 'network') {
        const address = page.locator('.setup-panel input[placeholder="https://streamarr.example.org"]')
        assert.equal(await address.inputValue(), '', 'Do not assume the temporary browser address is public')
        await address.fill(base + '/path')
        await page.locator('.setup-panel .q-field--error').waitFor()
        const viewport = page.viewportSize()
        await page.setViewportSize({ width: 320, height: 640 })
        const nav = page.locator('.setup-grid nav')
        await nav.locator('summary').click()
        await nav.locator('a[href$="step=finish"]').press('Enter')
        await page.locator('.setup-panel input:focus').waitFor()
        assert.equal(await nav.locator('details').evaluate(el => el.open), false)
        assert.equal(new URL(page.url()).searchParams.get('step'), 'network')
        await address.fill(base + '/')
        await page.setViewportSize(viewport)
      }
      if (saved) {
        const response = await saved
        assert.ok(response.ok())
        assert.equal((await response.json()).app_url, base)
      }
      if (discovery) {
        const response = await discovery
        assert.ok(response.ok())
        const services = await response.json()
        for (const profile of ['usenet', 'torrent']) {
          const service = services.find(item => item.profile === profile)
          assert.ok(service, profile)
          if (process.env.CHECK_DOWNLOADERS) {
            assert.equal(service.detected, true, profile)
            assert.equal(service.ready, profile === 'torrent', profile)
          }
        }
        if (process.env.CHECK_INDEXER) await checkIndexer(page)
      }
    }
    await page.locator('.setup-panel').getByText(base, { exact: false }).waitFor()
    assert.equal(await page.getByRole('checkbox').first().getAttribute('aria-checked'), 'true',
      'The first library should be scanned by default')
    const queued = page.waitForResponse(r=>r.url().endsWith('/api/tasks/scan_media_libraries/run'))
    await page.getByRole('button',{name:/Scan starten|start scan/i}).click()
    assert.ok((await queued).ok())
    await page.waitForURL(url => url.pathname.startsWith('/admin/tasks/scan/'))
    if (process.env.CHECK_FIRST_PLAYBACK) await checkFirstPlayback(page, email, password)
    if (process.env.CHECK_EMPTY_SCAN) await checkEmptyScan(page, folder)
    await page.getByRole('link',{name:/Zur Startseite|Go to home/i}).click()
    await page.waitForURL(base+'/')
    if (process.env.CHECK_EMPTY_SCAN) {
      await page.locator('.library-empty a[href="/admin/libraries/movies"]').getByText(folder, { exact: true }).waitFor()
    }
    await page.goto(base + '/admin/setup?step=libraries')
    await page.waitForURL(base + '/admin/settings')
    const siteName = page.locator('.settings-panel .q-input input:visible').first()
    await siteName.waitFor()
    assert.equal(await siteName.inputValue(), 'Launch test')
    assert.equal(await page.locator('a[href^="/admin/setup"]').count(), 0)
    assert.equal((await page.request.post(base+'/api/install/setup',{data:{
      email,password,first_name:'Install',last_name:'Test'
    }})).status(),403)
    for (const section of ['requests', 'issues']) {
      const endpoints = section === 'requests' ? ['requests', 'access'] : ['issues']
      await checkAcquisition(page, () => page.goto(base + '/admin/' + section), ...endpoints)
      assert.equal(await page.locator('.inbox').getByRole('tab').count(), 0)
    }
    await checkAcquisition(page, () => page.goto(base + '/admin/settings?section=automation'),
      'issue-policy', 'policy')
    await checkMissingFavorites(page)
    if (process.env.CHECK_DOWNLOADERS) await checkRuntimeConfiguration(page)
    if (process.env.STREAMARR_TEST_CREDENTIAL_FILE) {
      require('node:fs').writeFileSync(process.env.STREAMARR_TEST_CREDENTIAL_FILE, password, { flag: 'wx', mode: 0o600 })
    }
    await checkController(page)
    await checkMobileHistory(page)
    if (process.env.CHECK_FIRST_PLAYBACK) await checkMusic(page, email, password)
    console.log('Gamepad hotplug, offline recovery, login, reload, library activation, scan, repeat setup and acquisition checks passed')
  } catch (error) {
    const redact = text => text.replaceAll(password, '[redacted]').replaceAll(key || password, '[redacted]')
    console.error(new URL(page.url()).pathname, error.name, redact(error.message.split('\n').slice(0,5).join(' ')))
    console.error(redact(await page.locator('body').innerText()).slice(-480))
    process.exitCode = 1
  } finally { await browser.close() }
}
main().catch(e=>{ console.error(e.name);process.exitCode=1 })
