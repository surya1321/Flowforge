'use strict'
const {chromium}=require('playwright-core')
const {spawn}=require('node:child_process')
const {once}=require('node:events')
const fs=require('node:fs/promises')
const os=require('node:os')
const path=require('node:path')
const assert=require('node:assert/strict')

async function check(browser,width,practice) {
  const source=practice?'UKG_demo':'ShiftGrid'
  const target=practice?'ADP_demo':'WageHub'
  const variant=practice?'--practice':'--api-lab'
  const tmp=await fs.mkdtemp(path.join(os.tmpdir(),'flow-workflows-'))
  const server=spawn('python',['server.py',variant,'--db',path.join(tmp,'demo.db'),'--port','0'],
    {cwd:__dirname,stdio:['ignore','pipe','inherit']})
  const stopped=once(server,'exit')
  let page
  try {
    const [first]=await once(server.stdout,'data',{signal:AbortSignal.timeout(10000)})
    const url=new URL(first.toString().trim())
    assert.equal(url.hostname,'127.0.0.1')
    const mobile=width<500
    page=await browser.newPage({viewport:{width,height:890},isMobile:mobile,hasTouch:mobile})
    page.setDefaultTimeout(7000)
    const errors=[],calls=[]
    page.on('pageerror',e=>errors.push(e.message))
    await page.route('**/*',route=>{
      const req=route.request()
      const address=new URL(req.url())
      if(address.origin!==url.origin){
        errors.push('Unexpected external call')
        return route.abort()
      }
      if(req.method()==='POST')calls.push([address.pathname,req.postDataJSON()])
      return route.continue()
    })
    const el=id=>page.locator('#'+id)
    const button=name=>page.locator('#flowEditor button[value="'+name+'"]')
    const state=name=>el('state').filter({hasText:new RegExp('^'+name+'$')}).waitFor()
    async function open() {
      await el('apiRoute').waitFor()
      await el('workflow').click()
      await el('flowEditor').waitFor()
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
    }
    await page.goto(url.href)
    await open()
    assert.ok(await el('flowImport').isDisabled())
    assert.ok(await el('flowSave').isDisabled())
    if (mobile) {
      await button(source).tap()
      await button(target).tap()
    } else {
      await button('TimeDesk').dragTo(el('flowTo'))
      assert.match(await el('flowTo').textContent(),/Add destination/)
      await button(source).dragTo(el('flowFrom'))
      await button(target).dragTo(el('flowTo'))
    }
    assert.match(await el('flowFrom').textContent(),new RegExp(source))
    assert.match(await el('flowTo').textContent(),new RegExp(target))
    assert.match(await el('flowReview').textContent(),/Human approval/)
    assert.equal(await el('flowSteps').locator('li').count(),5)
    await el('flowSave').click()
    if(process.env.FLOW_SCREENSHOTS)await page.screenshot({path:path.join(process.env.FLOW_SCREENSHOTS,'workflow'+variant+'-'+width+'.png'),fullPage:true})
    await page.reload()
    await open()
    await el('flowSaved').selectOption('0')
    assert.match(await el('flowFrom').textContent(),new RegExp(source))
    assert.match(await el('flowTo').textContent(),new RegExp(target))
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
    assert.deepEqual(calls,[])
    await el('flowWeek').fill('2027-01-10')
    await el('flowImport').click()
    await state(practice?'payee review':'ready')
    assert.deepEqual(calls,[['/api/plan',{source,target,period:'2027-01-10'}]])
    assert.equal(await el('activeRoute').locator('span').textContent(),source+' → '+target)
    assert.equal(await el('approve').isVisible(),!practice)
    assert.ok(await el('sync').isHidden())
    await open()
    await button('TimeDesk').press('Enter')
    assert.match(await el('flowFrom').textContent(),/TimeDesk/)
    await el('flowImport').click()
    await el('error').waitFor()
    assert.match(await el('error').textContent(),/Another run/)
    await el('flowSaved').selectOption('0')
    await el('flowImport').click()
    await state(practice?'payee review':'ready')
    assert.equal(calls.length,2)
    if (practice) {
      await el('practiceError').click()
      await state('payment hold')
      await open()
      assert.match(await el('flowReview').innerText(),/Payment hold/)
      if(process.env.FLOW_SCREENSHOTS)await page.screenshot({path:path.join(process.env.FLOW_SCREENSHOTS,'workflow-hold-'+width+'.png'),fullPage:true})
      await el('flowImport').click()
      await state('payment hold')
      assert.ok(await el('approve').isHidden())
      await el('practiceFix').click()
      await state('ready')
    }
    await el('approve').click()
    await state('approved')
    await el('deliver').click()
    await state('staged')
    await el('sync').click()
    await state('reconciled')
    await open()
    assert.match(await el('flowVerify').innerText(),/Matched/)
    await el('flowDelete').click()
    assert.ok(await el('flowSaved').isDisabled())
    assert.equal(await el('runs').locator('option').count(),1)
    await page.evaluate(()=>{
      Object.defineProperty(window,'localStorage',{get(){throw new Error('Disabled storage')}})
    })
    await el('work').click()
    await open()
    assert.ok(await el('flowSave').isDisabled())
    assert.match(await el('flowHint').innerText(),/storage unavailable/)
    assert.deepEqual(errors,[])
    console.log('PASS '+width+'px '+variant+' · workflow selection, reload, draft protection, approval, delivery and receipt')
  } finally {
    if (page) await page.close()
    server.kill()
    await stopped
    await fs.rm(tmp,{recursive:true,force:true})
  }
}

;(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH||'/usr/bin/chromium'})
  try {
    for (const practice of [false,true]) for (const width of [1366,375]) await check(browser,width,practice)
  } finally {await browser.close()}
})().catch(error=>{console.error(error);process.exitCode=1})
