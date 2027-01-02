'use strict'
// Deliberately separate browser contexts. No shared cookies or browser storage.
const { chromium } = require('playwright-core')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const fs = require('node:fs/promises')
const os = require('node:os')
const path = require('node:path')
const assert = require('node:assert/strict')

async function check(browser, width) {
  const dir=await fs.mkdtemp(path.join(os.tmpdir(),'flow-review-'))
  const server=spawn('python',['server.py','--practice','--dual-review','--port','0','--db',path.join(dir,'demo.db')],
    {cwd:__dirname,stdio:['ignore','pipe','inherit']})
  const stopped=once(server,'exit')
  const pages=[], errors=[]
  try {
    const lines=createInterface({input:server.stdout})
    const links={}
    for await (const line of lines) {
      const [role,url]=line.trim().split(' ')
      assert.ok(['preparer','reviewer'].includes(role),'Expected two private role links.')
      links[role]=new URL(url)
      if (links.preparer && links.reviewer) break
    }
    assert.ok(links.preparer && links.reviewer && links.preparer.hash!==links.reviewer.hash)
    const mobile=width===375
    async function open(role) {
      const url=links[role]
      assert.equal(url.hostname,'127.0.0.1')
      const page=await browser.newPage({viewport:{width,height:870},isMobile:mobile,hasTouch:mobile})
      pages.push(page)
      page.setDefaultTimeout(9000)
      page.on('pageerror',e=>errors.push(e.message))
      await page.route('**/*',route=>{
        if (new URL(route.request().url()).origin===url.origin) return route.continue()
        errors.push('Unexpected external request')
        return route.abort()
      })
      await page.goto(url.href)
      await page.locator('#accessRole').waitFor()
      assert.equal((await page.locator('#accessRole').innerText()).toLowerCase(),role)
      assert.ok(!new URL(page.url()).hash)
      return page
    }
    async function state(page,label) {
      await page.locator('#state').filter({hasText:new RegExp('^'+label+'$')}).waitFor()
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),width+'px overflow at '+label)
    }
    async function hidden(page,ids) {
      for (const id of ids.split(' ')) assert.ok(await page.locator('#'+id).isHidden(),id+' should be hidden')
    }
    async function click(page,id) {
      const button=page.locator('#'+id)
      await button.waitFor()
      if (mobile) await button.tap()
      else await button.press('Enter')
    }
    const preparer=await open('preparer')
    const reviewer=await open('reviewer')
    const prep=id=>click(preparer,id)
    const review=id=>click(reviewer,id)
    await hidden(reviewer,'builder workflow import apiRoute demo sample')
    await reviewer.locator('#welcome').waitFor()
    await prep('pull')
    await state(preparer,'payee review')
    await preparer.locator('#sourceCheck').waitFor()
    await prep('practiceError')
    await state(preparer,'payment hold')
    await hidden(preparer,'approve submitReview returnReview deliver')
    await prep('practiceFix')
    await state(preparer,'ready')
    await hidden(preparer,'approve')
    await prep('submitReview')
    await state(preparer,'awaiting review')
    await hidden(preparer,'approve submitReview returnReview deliver')
    await review('refresh')
    await state(reviewer,'awaiting review')
    await hidden(reviewer,'edit mapping payeeActions deliver sync export pausePayees')
    await review('openReview')
    await reviewer.locator('#returnReason').selectOption('payees')
    await review('returnToPreparer')
    await state(reviewer,'returned')
    await prep('refresh')
    await state(preparer,'returned')
    assert.equal(await preparer.locator('#reviewReason').innerText(),'Check payee details')
    await hidden(preparer,'submitReview approve')
    await prep('practiceFix')
    await prep('submitReview')
    await state(preparer,'awaiting review')
    await reviewer.reload()
    await state(reviewer,'awaiting review')
    await reviewer.locator('#sourceCheck').waitFor()
    assert.ok(await reviewer.locator('.records .scroll').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    if (process.env.FLOW_SCREENSHOTS) {
      await reviewer.screenshot({path:path.join(process.env.FLOW_SCREENSHOTS,'review-'+width+'.png'),fullPage:true})
    }
    // Expire the exact revision the reviewer just loaded.
    await prep('practiceError')
    await state(preparer,'payment hold')
    await review('approve')
    await reviewer.locator('#error').waitFor()
    await state(reviewer,'payment hold')
    await hidden(reviewer,'approve returnReview')
    await prep('practiceFix')
    await prep('submitReview')
    await state(preparer,'awaiting review')
    await review('refresh')
    await state(reviewer,'awaiting review')
    await review('approve')
    await state(reviewer,'approved')
    await hidden(reviewer,'approve deliver export sync')
    await prep('refresh')
    await state(preparer,'approved')
    await prep('deliver')
    await state(preparer,'staged')
    await prep('pausePayees')
    await state(preparer,'payee review')
    await prep('practiceFix')
    await hidden(preparer,'confirmPayees sync')
    await prep('submitReview')
    await state(preparer,'awaiting review')
    await review('refresh')
    await state(reviewer,'awaiting review')
    await hidden(reviewer,'approve sync deliver')
    await review('confirmPayees')
    await state(reviewer,'staged')
    await hidden(reviewer,'sync export')
    await prep('refresh')
    await state(preparer,'staged')
    await prep('sync')
    await state(preparer,'reconciled')
    await review('refresh')
    await state(reviewer,'reconciled')
    await hidden(reviewer,'approve deliver sync export')
    const [file]=await Promise.all([reviewer.waitForEvent('download'),review('audit')])
    const audit=await fs.readFile(await file.path(),'utf8')
    assert.match(audit,/preparer/i)
    assert.match(audit,/reviewer/i)
    for (const url of Object.values(links)) assert.ok(!audit.includes(url.hash.slice(1)))
    assert.deepEqual(errors,[])
    console.log('PASS '+width+'px · separate review, return, stale decision, payee recheck, reconciliation and audit')
  } finally {
    server.kill()
    await stopped
    for (const page of pages) await page.close()
    await fs.rm(dir,{recursive:true,force:true})
  }
}

;(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||'/usr/bin/chromium'})
  try {
    for (const width of [1366,375]) await check(browser,width)
  } finally { await browser.close() }
})().catch(err=>{console.error(err);process.exitCode=1})
