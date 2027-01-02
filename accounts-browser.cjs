'use strict'
// Two independent Chromium profiles and an isolated, disposable account pair.
const { chromium } = require('playwright-core')
const { spawn, spawnSync } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const { randomBytes } = require('node:crypto')
const fs = require('node:fs/promises')
const os = require('node:os')
const path = require('node:path')
const assert = require('node:assert/strict')

async function check(browser,width) {
  const mobile=width===375
  const dir=await fs.mkdtemp(path.join(os.tmpdir(),'flow-signin-'))
  const roster=path.join(dir,'local.json')
  const passwords={casey:randomBytes(24).toString('hex'),robin:randomBytes(24).toString('hex')}
  const pages=[], errors=[], tokens=[]
  let server, stopped
  try {
    const setup=spawnSync('python',['-c',`
import json, sys
from accounts import enroll
credentials = json.load(sys.stdin)
for role, name in [('preparer', 'casey'), ('reviewer', 'robin')]:
    enroll(sys.argv[1], 'Orchard', role, name, credentials[name])
`,roster],{cwd:__dirname,input:JSON.stringify(passwords),timeout:20000})
    assert.equal(setup.status,0,'Could not enroll test accounts')
    server=spawn('python',['server.py','--practice','--accounts',roster,'--port','0','--db',path.join(dir,'test.db')],
      {cwd:__dirname,stdio:['ignore','pipe','inherit']})
    stopped=once(server,'exit')
    const lines=createInterface({input:server.stdout})
    const [address]=await once(lines,'line',{signal:AbortSignal.timeout(15000)})
    const url=new URL(address)
    assert.ok(url.hostname==='127.0.0.1' && url.href===url.origin+'/')
    async function open() {
      const page=await browser.newPage({viewport:{width,height:850},isMobile:mobile,hasTouch:mobile})
      pages.push(page)
      page.setDefaultTimeout(12000)
      await page.clock.install()
      page.on('pageerror',err=>errors.push(err.name))
      await page.route('**/*',route=>{
        if (new URL(route.request().url()).origin===url.origin) return route.continue()
        errors.push('Unexpected external request')
        return route.abort()
      })
      await page.goto(url.href)
      await loggedOut(page)
      return page
    }
    async function capture(page,name) {
      if (process.env.FLOW_SCREENSHOTS) {
        await page.screenshot({path:path.join(process.env.FLOW_SCREENSHOTS,name+'-'+width+'.png'),fullPage:true})
      }
    }
    async function click(page,id) {
      const control=page.locator('#'+id)
      if (mobile) await control.tap()
      else await control.press('Enter')
    }
    async function layout(page) {
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'Viewport overflow')
      assert.ok(page.url()===url.href,'Unexpected data in URL')
      const storage=await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage,document.cookie]))
      for (const secret of [...tokens,...Object.values(passwords)]) assert.ok(!storage.includes(secret))
      assert.ok(!storage.includes('flow-auth'))
    }
    async function loggedOut(page) {
      await page.locator('#username').waitFor()
      assert.ok(await page.locator('#workspaceBody').isHidden())
      assert.ok(await page.locator('#workspaceHeader').isHidden())
      assert.ok(!await page.locator('#password').inputValue())
      assert.equal(await page.locator('#rows tr,#history li').count(),0)
      await layout(page)
    }
    async function login(page,name,valid=true) {
      await page.fill('#username',name)
      await page.fill('#password',valid ? passwords[name] : randomBytes(21).toString('hex'))
      const [res]=await Promise.all([page.waitForResponse(url.origin+'/api/login'),click(page,'loginButton')])
      if (!valid) {
        assert.equal(res.status(),401)
        await page.locator('#loginError').waitFor()
        return loggedOut(page)
      }
      assert.equal(res.status(),200)
      const session=await res.json()
      tokens.push(session.token)
      await page.locator('#actor').waitFor()
      assert.equal(await page.innerText('#actor'),name)
      assert.equal(await page.innerText('#accessRole'),name==='casey'?'Preparer':'Reviewer')
      assert.ok(await page.locator('#login').isHidden())
      assert.ok(!await page.inputValue('#password'))
      await layout(page)
      return session.expires_in
    }
    async function state(page,name) {
      await page.locator('#state').filter({hasText:new RegExp('^'+name+'$')}).waitFor()
      await layout(page)
    }
    async function logout(page) {
      const [res]=await Promise.all([page.waitForResponse(url.origin+'/api/logout'),click(page,'logout')])
      assert.equal(res.status(),200)
      await loggedOut(page)
      await page.locator('#loginNotice').filter({hasText:'You signed out'}).waitFor()
    }

    const preparer=await open()
    await capture(preparer,'signin')
    await login(preparer,'casey',false)
    await login(preparer,'casey')
    await click(preparer,'pull')
    await state(preparer,'payee review')
    await click(preparer,'practiceError')
    await state(preparer,'payment hold')
    assert.ok(await preparer.locator('#submitReview').isHidden())
    await click(preparer,'practiceFix')
    await state(preparer,'ready')
    await click(preparer,'submitReview')
    await state(preparer,'awaiting review')
    assert.ok(await preparer.locator('#approve').isHidden())

    const reviewer=await open()
    await login(reviewer,'robin')
    await state(reviewer,'awaiting review')
    assert.ok(await reviewer.locator('#import').isHidden())
    await capture(reviewer,'named-review')
    await reviewer.selectOption('#returnReason','payees')
    await click(reviewer,'returnToPreparer')
    await state(reviewer,'returned')
    await click(preparer,'refresh')
    await state(preparer,'returned')
    await click(preparer,'practiceFix')
    await state(preparer,'ready')
    await click(preparer,'submitReview')
    await state(preparer,'awaiting review')
    await click(reviewer,'refresh')
    await state(reviewer,'awaiting review')
    await click(reviewer,'approve')
    await state(reviewer,'approved')
    assert.ok(await reviewer.locator('#deliver').isHidden())
    await click(preparer,'refresh')
    await state(preparer,'approved')
    await click(preparer,'deliver')
    await state(preparer,'staged')
    await click(preparer,'sync')
    await state(preparer,'reconciled')
    await click(reviewer,'refresh')
    await state(reviewer,'reconciled')
    await capture(reviewer,'named-receipt')
    const [file]=await Promise.all([reviewer.waitForEvent('download'),click(reviewer,'audit')])
    const audit=await fs.readFile(await file.path(),'utf8')
    assert.ok(audit.includes('Preparer (casey)') && audit.includes('Reviewer (robin)'))
    for (const secret of [...tokens,...Object.values(passwords)]) assert.ok(!audit.includes(secret))

    await logout(reviewer)
    // A new login invalidates the old session for that account. A 401 must
    // remove previously visible payroll records from the first browser.
    await login(reviewer,'casey')
    await click(preparer,'refresh')
    await loggedOut(preparer)
    await preparer.locator('#loginNotice').filter({hasText:'session ended'}).waitFor()
    await reviewer.reload()
    await loggedOut(reviewer)
    // Advance the browser clock alone to exercise automatic local cleanup.
    // The real server should see a logout before its own clock expires.
    const lifetime=await login(reviewer,'robin')
    await state(reviewer,'reconciled')
    await reviewer.clock.fastForward((lifetime+1)*1000)
    await loggedOut(reviewer)
    await reviewer.locator('#loginNotice').filter({hasText:'session ended'}).waitFor()
    const revoked=await reviewer.request.get(url.origin+'/api',{headers:{Authorization:'Bearer '+tokens.at(-1)}})
    assert.equal(revoked.status(),401)
    assert.deepEqual(errors,[])
    console.log('PASS '+width+'px · named sign-in, return, approval, reconciliation, audit, logout, revocation, reload and expiry')
  } finally {
    for (const page of pages) await page.close()
    if (server) {
      server.kill()
      await stopped
    }
    await fs.rm(dir,{recursive:true,force:true})
  }
}

;(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||'/usr/bin/chromium'})
  try {
    for (const width of [1366,375]) await check(browser,width)
  } finally { await browser.close() }
})().catch(err=>{console.error(String(err.stack || err).replace(/[A-Za-z0-9_-]{32,}/g,"[redacted]"));process.exitCode=1})
