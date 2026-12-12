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
    await page.waitForTimeout(450)
    await page.getByText(/Datenbank erreichbar|Database available/i).waitFor()
    await next()
    await page.waitForTimeout(450)
    const inputs = page.locator('input:visible')
    for (const [i,value] of ['Install','Test',email,password,password].entries()) await inputs.nth(i).fill(value)
    await next()
    await page.waitForTimeout(450)
    await page.getByRole('button',{name:/Installation abschließen|complete setup/i}).click()
    await page.waitForURL('**/auth/login?**')
    console.log('Setup redirected to login')
    await page.locator('input[type=email]:visible').fill(email)
    await page.locator('input[type=password]:visible').fill(password)
    await page.locator('input[type=password]:visible').press('Enter')
    await page.waitForURL(url=>url.pathname==='/admin/setup')
    await page.reload()
    await page.locator('a[href*="libraries/create?setup"]').click()
    await page.locator('form input').first().fill('Cinema')
    await page.locator('form .q-select').first().click()
    await page.getByRole('option').filter({ hasText:/filme|movies/i }).first().click()
    await page.locator('form input[value="/library/movies"]').first().waitFor()
    await page.locator('form button[type=submit]').click()
    await page.waitForURL('**/admin/setup?step=libraries')
    await page.getByText('Cinema',{exact:true}).first().waitFor()
    await page.locator('nav a[href*="step=finish"]').click()
    assert.equal(await page.getByRole('checkbox').first().getAttribute('aria-checked'), 'true',
      'The first library should be scanned by default')
    const queued = page.waitForResponse(r=>r.url().endsWith('/api/tasks/scan_media_libraries/run'))
    await page.getByRole('button',{name:/Zur Startseite|Go to home/i}).click()
    assert.ok((await queued).ok())
    await page.waitForURL(base+'/')
    assert.equal((await page.request.post(base+'/api/install/setup',{data:{
      email,password,first_name:'Install',last_name:'Test'
    }})).status(),403)
    console.log('Login, reload, first library, scan and repeat setup checks passed')
  } catch (error) {
    console.error(new URL(page.url()).pathname, error.name, error.message.split('\n')[0].replaceAll(password,'[redacted]'))
    console.error((await page.locator('body').innerText()).replaceAll(password,'[redacted]').slice(-480))
    process.exitCode = 1
  } finally { await browser.close() }
}
main().catch(e=>{ console.error(e.name);process.exitCode=1 })
