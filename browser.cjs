'use strict'
const { chromium } = require('playwright-core')
const { spawn, execFileSync } = require('node:child_process')
const { once } = require('node:events')
const fs = require('node:fs/promises')
const os = require('node:os')
const path = require('node:path')
const assert = require('node:assert/strict')

async function exercise(browser, width, mode='demo') {
  const tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'payroll-e2e-'))
  const args = ['server.py', '--port', '0', '--db', path.join(tmp, 'demo.db')]
  const fixture = path.join(__dirname, 'examples', 'synthetic-time.csv')
  if (mode==='api') args.push('--api-lab')
  if (mode==='profile') {
    const profile = path.join(tmp, 'client.json')
    execFileSync('python', ['onboard.py',fixture,'examples/synthetic-crosswalk.csv','--output',profile],
      {cwd:__dirname,timeout:15000})
    args.push('--tenant','Synthetic','--profile',profile)
  }
  const server = spawn('python', args,
    { cwd: __dirname, stdio: ['ignore', 'pipe', 'inherit'] })
  const stopped = once(server, 'exit')
  let page
  try {
    const [first] = await once(server.stdout, 'data', {signal: AbortSignal.timeout(10000)})
    const url = new URL(first.toString().trim())
    assert.equal(url.hostname, '127.0.0.1')
    assert.equal((await fetch(url.origin+'/api')).status, 401)
    page = await browser.newPage({viewport:{width,height:850}, isMobile:width<500, hasTouch:width<500})
    page.setDefaultTimeout(8000)
    const problems = []
    page.on('pageerror', err => problems.push(err.message))
    await page.route('**/*', route => {
      if (new URL(route.request().url()).origin === url.origin) return route.continue()
      problems.push('Unexpected external request')
      return route.abort()
    })
    const field = id => page.locator('#'+id)
    async function stage(expected, count=1) {
      await field('state').filter({hasText: new RegExp('^'+expected+'$')}).waitFor()
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
        width+'px overflow at '+expected)
      assert.equal(await field('runs').locator('option').count(),count)
      assert.equal(await field('error').isVisible(),false)
    }
    async function download(id) {
      const [file] = await Promise.all([page.waitForEvent('download'), field(id).click()])
      return fs.readFile(await file.path(),'utf8')
    }
    async function upload(id, text) {
      await field(id).setInputFiles({name:'fixture.csv',mimeType:'text/csv',buffer:Buffer.from(text)})
    }
    await page.goto(url.href)
    if (mode==='api') {
      await field('apiRoute').waitFor()
      assert.match(await field('apiMode').innerText(),/Synthetic/)
      assert.equal(await field('apiPeriod').inputValue(), '2027-01-03')
      let count=0
      for (const [source,target,period] of [
        ['TimeDesk','PayDesk','2027-01-03'],['ShiftGrid','WageHub','2027-01-10'],
        ['TimeDesk','WageHub','2027-01-17'],['ShiftGrid','PayDesk','2027-01-24']
      ]) {
        ++count
        await field('apiSource').selectOption(source)
        await field('apiTarget').selectOption(target)
        await field('apiPeriod').fill(period)
        const from = await field('sourceDetail').textContent()
        const to = await field('targetDetail').textContent()
        assert.match(from, source==='TimeDesk' ? /GET.*\/v1\/time.*Bearer/ : /POST.*\/v2\/shifts\/search.*API key/)
        assert.match(to, target==='PayDesk' ? /POST.*\/v1\/batches.*API key/ : /PUT.*\/v2\/earnings\/\{batch\}.*Bearer/)
        await field('pull').click()
        await stage('ready',count)
        assert.match(await field('stats').innerText(),source==='TimeDesk' ? /27\.75/ : /25\.50/)
        const route=source+' → '+target
        assert.equal((await field('activeRoute').innerText()).trim(),route)
        assert.ok(await field('sync').isHidden())
        await field('approve').click()
        await stage('approved',count)
        await field('deliver').click()
        await stage('staged',count)
        if (count===1) {
          await page.reload()
          await stage('staged',count)
        }
        // Next-import selectors must not reroute an approved batch.
        await field('apiTarget').selectOption(target==='PayDesk'?'WageHub':'PayDesk')
        assert.equal((await field('activeRoute').innerText()).trim(),route)
        assert.ok(await field('ack').isHidden())
        assert.ok(await field('match').isHidden())
        const sync = page.waitForRequest(r=>r.url().endsWith('/api/sync'))
        await field('sync').click()
        assert.deepEqual(Object.keys((await sync).postDataJSON()).sort(),['id','version'])
        await stage('reconciled',count)
        assert.match(await field('step').innerText(),new RegExp(target))
        assert.ok(await field('sync').isHidden())
        assert.match(await download('audit'),/API/)
        assert.match(await download('receipt'),/accepted/)
        await field('apiTarget').selectOption(target)
        const replay=page.waitForResponse(r=>r.url().endsWith('/api/pull'))
        await field('pull').click()
        assert.equal((await replay).status(),200)
        await field('refresh').click()
        await stage('reconciled',count)
      }
      assert.deepEqual(problems,[])
      console.log('PASS '+width+'px · four API pairs, frozen routes, approval, delivery, receipts and replay')
      return
    }
    assert.ok(await field('apiRoute').isHidden())
    if (mode==='profile') {
      await field('welcome').waitFor()
      assert.ok(await field('demo').isHidden())
      assert.ok(await field('sample').isHidden())
      await field('maps').click()
      assert.match(await field('groups').innerText(), /D102/)
      await field('work').click()
      await upload('upload',await fs.readFile(fixture,'utf8'))
      await stage('ready')
      assert.match(await field('stats').innerText(),/23\.00/)
      await field('approve').click()
      await stage('approved')
      const artifact = await download('export')
      assert.match(artifact, /,T004,E002,2026-12-23,NIGHT,D102,South,6\.25/)
      await field('deliver').click()
      await stage('delivered')
      assert.ok(await field('ack').isHidden())
      const [head,...rows] = artifact.trim().split(/\r?\n/)
      await upload('receiptFile',[head+',status', ...rows.reverse().map(line=>line+',accepted')].join('\n'))
      await stage('reconciled')
      assert.match(await download('audit'),/Manual receipt matched every entry · 23\.00 hours/)
      assert.deepEqual(problems,[])
      console.log('PASS '+width+'px · profile build, mappings, custom CSV, export, reordered manual receipt')
      return
    }
    await field('demo').waitFor()
    assert.equal(new URL(page.url()).hash,'')
    const sample = await download('sample')
    await upload('upload','wrong,headers\n1,2\n')
    await field('error').waitFor()
    assert.equal(await field('runs').locator('option').count(),0)
    await field('demo').click()
    await stage('blocked')
    assert.ok(await field('approve').isHidden())
    assert.ok(await field('export').isHidden())
    await field('filter').selectOption('exceptions')
    assert.equal(await field('rows').locator('tr').count(),1)
    assert.match(await field('rows').innerText(),/NIGHT/)
    await field('target').fill('INCORRECT')
    await field('map').click()
    await stage('ready')
    assert.equal(await field('rows').locator('tr').count(),12)
    await field('edit').locator('summary').click()
    await field('existing').selectOption({label:'Earning codes · NIGHT → INCORRECT'})
    await field('replacement').fill('SHIFT')
    await field('correct').click()
    await field('history').getByText(/Corrected code NIGHT from INCORRECT to SHIFT/).waitFor()
    await field('approve').click()
    await stage('approved')
    const artifact = await download('export')
    assert.equal(artifact.trim().split('\n').length,13)
    assert.match(artifact,/,SHIFT,/)
    await field('deliver').click()
    await stage('delivered')
    await page.reload()
    await stage('delivered')
    assert.ok(await field('receipt').isHidden())
    const receipt = artifact.trim().split(/\r?\n/).map((v,i)=>v+(i?',accepted':',status')).join('\n')
    await upload('receiptFile', receipt.replace(',SHIFT,',',OTHER,'))
    await field('error').waitFor()
    assert.match(await field('error').innerText(), /mismatch.*T012.*earning/i)
    assert.equal(await field('state').textContent(),'delivered')
    assert.ok(await field('ack').isHidden())
    await upload('receiptFile', receipt)
    await stage('reconciled')
    assert.match(await field('history').innerText(), /Receipt held/)
    assert.equal((await download('receipt')).trim().replaceAll('\r',''),receipt)
    const audit = await download('audit')
    assert.match(audit,/reconciled/)
    assert.match(audit,/Receipt held/)
    assert.match(audit,/89\.75 hours/)
    const imported = page.waitForResponse(r=>r.url().endsWith('/api/import'))
    await upload('upload',sample)
    assert.equal((await imported).status(),200)
    await field('refresh').click()
    await stage('reconciled')
    assert.equal(await download('export'),artifact)
    assert.deepEqual(problems,[])
    console.log('PASS '+width+'px · import, override, approval, recovery, reconciliation, audit, replay')
  } finally {
    server.kill()
    await stopped
    if (page) await page.close()
    await fs.rm(tmp,{recursive:true,force:true})
  }
}

async function main() {
  const browser = await chromium.launch({executablePath:process.env.CHROMIUM_PATH})
  try {
    for (const width of [1366,375]) {
      await exercise(browser,width)
      await exercise(browser,width,'profile')
      await exercise(browser,width,'api')
    }
  } finally { await browser.close() }
}
main().catch(err => { console.error(err); process.exitCode = 1 })
