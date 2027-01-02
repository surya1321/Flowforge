'use strict'
const { chromium } = require('playwright-core')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const fs = require('node:fs/promises')
const os = require('node:os')
const path = require('node:path')
const assert = require('node:assert/strict')

async function review(browser, width, url) {
  const page = await browser.newPage({viewport:{width,height:820}, isMobile:width<500, hasTouch:width<500})
  page.setDefaultTimeout(6500)
  const issues = []
  page.on('pageerror', e=>issues.push(e.message))
  await page.route('**/*', route=>{
    if (new URL(route.request().url()).origin === url.origin) return route.continue()
    issues.push('Unrecognized network request')
    return route.abort()
  })
  try {
    const button = name=>page.getByRole('button',{name,exact:true})
    const worker = page.locator('#source-fields select[name="worker"]')
    const review = page.locator('#reviewed')
    const download = page.locator('#downloadRegistry')
    await page.goto(url.href)
    await page.locator('#welcome').waitFor()
    await page.locator('#builder').click()
    await button('Try mapping suggestions').click()
    await button('Use EmployeeIdentifier').waitFor()
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1))
    assert.equal(await worker.inputValue(),'')
    assert.ok(await review.isDisabled())
    await button('Use EmployeeIdentifier').click()
    assert.equal(await worker.inputValue(),'EmployeeIdentifier')
    assert.ok(await download.isDisabled())
    await page.locator('#recheck').click()
    assert.ok(await review.isDisabled())
    await worker.selectOption('')
    await button('Use EmployeeIdentifier').click()
    await button('Use WorkedDay').click()
    await button('Use DepartmentNumber').click()
    await button('Use WorkSiteId').click()
    assert.ok(await download.isDisabled())
    await page.locator('#recheck').click()
    await page.locator('#recheck').waitFor({state:'hidden'})
    assert.ok(await download.isDisabled())
    await review.check()
    const [file] = await Promise.all([page.waitForEvent('download'),download.click()])
    const raw = await fs.readFile(await file.path(),'utf8')
    assert.ok(!raw.includes('suggestion'))
    const data = JSON.parse(raw)
    assert.deepEqual(data.sources.PracticeTime.fields, {worker:'EmployeeIdentifier',day:'WorkedDay'})
    assert.deepEqual(data.targets.PracticePayroll.fields, {cost_center:'DepartmentNumber',site:'WorkSiteId'})
    await worker.selectOption('WorkedDay')
    assert.ok(await download.isDisabled())
    await page.locator('#recheck').click()
    await page.locator('#designIssues').waitFor()
    assert.ok(await review.isDisabled())
    assert.deepEqual(issues,[])
    console.log('PASS '+width+'px · local model advice, explicit choices, review, registry and conflict hold')
  } finally { await page.close() }
}

async function main() {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(),'flow-mapping-'))
  const server = spawn('python',['server.py','--port','0','--db',path.join(dir,'demo.db')],
    {cwd:__dirname,stdio:['ignore','pipe','inherit']})
  const stopped = once(server,'exit')
  let browser
  try {
    const [line] = await once(server.stdout,'data',{signal:AbortSignal.timeout(10000)})
    const url = new URL(line.toString().trim())
    assert.equal(url.hostname,'127.0.0.1')
    browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH})
    for (const width of [1366,375]) await review(browser,width,url)
  } finally {
    server.kill()
    await stopped
    if (browser) await browser.close()
    await fs.rm(dir,{recursive:true,force:true})
  }
}
main().catch(error=>{console.error(error);process.exitCode=1})
