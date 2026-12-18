// Only run against a fresh, disposable local Compose project.
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright')
const { randomBytes } = require('node:crypto')
const assert = require('node:assert/strict')
const base = 'http://127.0.0.1:' + Number(process.env.FRONTEND_PORT || 3000)

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_PATH })
  const page = await browser.newPage({ locale: 'de-DE' })
  const password = randomBytes(24).toString('hex') + 'Aa1!'
  const email = 'setup@example.org'
  const next = () => page.getByRole('button', { name: /weiter|continue/i }).first().click()
  page.setDefaultTimeout(15000)
  try {
    await page.route('**/*', route => route.request().url().startsWith(base+'/') ? route.continue() : route.abort())
    assert.equal((await (await page.request.get(base+'/api/install/status')).json()).installed, false)
    await page.goto(base)
    await page.waitForURL('**/install')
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
    for (const step of ['metadata', 'playback', 'extensions', 'network', 'finish']) {
      const discovery = step === 'extensions' && page.waitForResponse(r => r.url().endsWith('/api/downloaders/internal'))
      await page.getByRole('link',{name:/^(weiter|continue)$/i}).click()
      await page.waitForURL('**/admin/setup?step=' + step)
      if (discovery) assert.ok((await discovery).ok())
    }
    assert.equal(await page.getByRole('checkbox').first().getAttribute('aria-checked'), 'true',
      'The first library should be scanned by default')
    const queued = page.waitForResponse(r=>r.url().endsWith('/api/tasks/scan_media_libraries/run'))
    await page.getByRole('button',{name:/Scan starten|start scan/i}).click()
    assert.ok((await queued).ok())
    await page.waitForURL(url => url.pathname === '/admin/setup' && !!url.searchParams.get('run'))
    await page.getByRole('link',{name:/Zur Startseite|Go to home/i}).click()
    await page.waitForURL(base+'/')
    assert.equal((await page.request.post(base+'/api/install/setup',{data:{
      email,password,first_name:'Install',last_name:'Test'
    }})).status(),403)
    // A rendered admin shell alone does not prove that the API was deployed.
    const checkTab = async (endpoint, navigate) => {
      const response = page.waitForResponse(r =>
        new URL(r.url()).pathname === '/api/acquisition/' + endpoint && r.request().method() === 'GET')
      await navigate()
      const result = await response
      assert.equal(result.status(), 200, endpoint)
      assert.match(result.headers()['content-type'], /application\/json/)
    }
    await checkTab('cases', () => page.goto(base + '/admin/acquisition'))
    const tabs = page.locator('.inbox').getByRole('tab')
    for (const [index, endpoint] of ['overview/calendar', 'overview/missing', 'overview/upgrades', 'trash', 'policy'].entries()) {
      await checkTab(endpoint, () => tabs.nth(index + 1).click())
    }
    console.log('Login, reload, library activation, scan, repeat setup and acquisition checks passed')
  } catch (error) {
    console.error(new URL(page.url()).pathname, error.name, error.message.split('\n')[0].replaceAll(password,'[redacted]'))
    console.error((await page.locator('body').innerText()).replaceAll(password,'[redacted]').slice(-480))
    process.exitCode = 1
  } finally { await browser.close() }
}
main().catch(e=>{ console.error(e.name);process.exitCode=1 })
