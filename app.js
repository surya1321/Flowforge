'use strict'
const $ = id => document.getElementById(id)
const paths = {
  refresh: 'M4 11A8 8 0 1 1 6 18M4 5v6h6',
  down: 'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  up: 'M12 15V3M7 8l5-5 5 5M4 15v5h16v-5'
}
for (const b of document.querySelectorAll('[data-icon]')) {
  const icon = document.createElementNS('http://www.w3.org/2000/svg','svg')
  icon.setAttribute('viewBox','0 0 24 24')
  icon.setAttribute('width',17)
  icon.setAttribute('height',17)
  icon.setAttribute('aria-hidden',true)
  const path = document.createElementNS(icon.namespaceURI,'path')
  path.setAttribute('fill','none')
  path.setAttribute('stroke','currentColor')
  path.setAttribute('stroke-width',2)
  path.setAttribute('stroke-linejoin','round')
  path.setAttribute('stroke-linecap','round')
  path.setAttribute('d',paths[b.dataset.icon])
  icon.append(path)
  b.prepend(icon)
}

// Link mode can resume in this tab. Named sessions live in this document only.
let token = location.hash.slice(1), named = false, expiresAt = 0
if (token) history.replaceState(null, '', location.pathname)

async function startWorkspace() {
  try {
    const response=await fetch('/api/access')
    if (!response.ok) throw new Error()
    named=(await response.json()).named
    if (named===true) {
      token=''
      try { sessionStorage.removeItem('flow-auth') } catch { /* Storage may be disabled. */ }
      $('boot').hidden=true
      $('signIn').hidden=false
      const reason=history.state?.exit
      history.replaceState(null,'',location.pathname)
      if (reason) {
        $('loginNotice').hidden=false
        $('loginNotice').textContent=reason==='expired' ? 'Your session ended. Sign in again to continue.'
          : reason==='unconfirmed' ? 'This tab is signed out. Server sign-out could not be confirmed.'
          : 'You signed out.'
      }
      $('username').focus()
      return
    }
    if (named!==false) throw new Error()
    if (token) sessionStorage.setItem('flow-auth',token)
    else token=sessionStorage.getItem('flow-auth')
    $('boot').hidden=true
    showConsole()
    await request()
  } catch {
    $('boot').textContent='Workspace unavailable. Check the local server and reload this page.'
  }
}

function showConsole() {
  $('signIn').hidden=true
  $('workspaceHeader').hidden=$('workspaceBody').hidden=false
}

async function leaveWorkspace(reason) {
  if (!named || !token) return
  const bearer=token
  token=''
  $('workspaceHeader').hidden=$('workspaceBody').hidden=true
  $('boot').textContent='Signing out…'
  $('boot').hidden=false
  // Hide payroll before contacting the service. Reload to discard the entire
  // document so that forms, tables and in-memory files cannot cross accounts.
  try {
    const response=await fetch('/api/logout',{
      method:'POST',keepalive:true,body:'{}',signal:AbortSignal.timeout(4000),
      headers:{Authorization:'Bearer '+bearer,'Content-Type':'application/json'}
    })
    if (!response.ok && response.status!==401 && reason==='logout') reason='unconfirmed'
  } catch {
    if (reason==='logout') reason='unconfirmed'
  }
  if (reason!=='navigation') {
    history.replaceState({exit:reason},'',location.pathname)
    location.reload()
  }
}

$('logout').onclick=()=>leaveWorkspace('logout')
window.addEventListener('pagehide',()=>leaveWorkspace('navigation'))
window.addEventListener('pageshow',event=>{
  if (named && event.persisted) location.reload()
})
document.addEventListener('visibilitychange',()=>{
  if (named && Date.now()>=expiresAt) leaveWorkspace('expired')
})

$('login').onsubmit=async event=>{
  event.preventDefault()
  const button=$('loginButton')
  if (button.disabled) return
  button.disabled=true
  button.textContent='Signing in…'
  $('loginError').hidden=$('loginNotice').hidden=true
  try {
    const started=Date.now()
    const body=JSON.stringify({username:$('username').value.trim(),password:$('password').value})
    $('password').value=''
    const response=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body})
    if (!response.ok) {
      $('loginError').textContent=response.status===429 ? 'Too many attempts. Wait before trying again.'
        : response.status===401 ? 'Check your username and password.' : 'Sign-in unavailable. Check the local server.'
      $('loginError').hidden=false
      $('password').focus()
      return
    }
    const data=await response.json()
    if (!data.token || !(data.expires_in>0)) throw new Error()
    token=data.token
    expiresAt=started+1000*data.expires_in
    setTimeout(()=>leaveWorkspace('expired'),Math.max(0,expiresAt-Date.now()))
    $('login').reset()
    if (!await request()) return leaveWorkspace('expired')
    showConsole()
    $('logout').hidden=false
    $('title').focus()
  } catch {
    $('loginError').textContent='Unable to sign in. Check the local server and try again.'
    $('loginError').hidden=false
  } finally {
    button.disabled=false
    button.textContent='Sign in'
  }
}
const groups = {
  worker:['workers','Worker IDs'],
  code:['codes','Earning codes'],
  department:['departments','Departments'],
  location:['locations','Locations']
}
const stages = {
  blocked: ['Resolve exceptions','Check flagged entries. Reimport a corrected batch for any missing approvals, sign-offs or invalid time.'],
  ready: ['Ready for approval','Review every entry and the total hours. Approval locks this file and prevents another approval for this pay period.'],
  approved: ['File locked','Stage the approved file in the local outbox. No external payroll system will receive it.'],
  delivered: ['Check the receipt','Upload the exported CSV with an additional status column set to accepted, or try a simulated receipt.'],
  reconciled: ['Reconciled','The receipt matched every entry and hour. See Activity for the receipt source.']
}
let workspace, run, missing, existing, busy = false, view = 'work'

function node(tag, text, className) {
  const item = document.createElement(tag)
  if (text !== undefined) item.textContent = text
  if (className) item.className = className
  return item
}

function save(blob, name) {
  const a = node('a')
  const url = URL.createObjectURL(blob)
  a.href = url
  a.download = name
  document.body.append(a)
  a.click()
  a.remove()
  setTimeout(()=>URL.revokeObjectURL(url),60000)
}

function showTable() {
  const q = $('search').value.trim().toLowerCase()
  const filter = $('filter').value
  $('rows').replaceChildren()
  for (const r of run.rows) {
    const bad = r.errors.length > 0
    if ((filter==='valid' && bad) || (filter==='exceptions' && !bad)) continue
    const fields = [r.entry,r.day,r.hours,...Object.keys(groups).map(k=>r[k]), ...Object.values(r.mapped), ...r.errors]
    if (q && !fields.join(' ').toLowerCase().includes(q)) continue
    const row = node('tr',undefined,bad?'problem':'')
    const entry = node('td',r.entry)
    entry.append(node('small',r.department+' / '+r.location))
    entry.append(node('small','→ '+(r.mapped.department || 'Missing')+' / '+(r.mapped.location || 'Missing')))
    const worker = node('td',r.worker)
    const code = node('td',r.code)
    worker.append(node('small','→ '+(r.mapped.worker || 'Missing')))
    code.append(node('small','→ '+(r.mapped.code || 'Missing')))
    const status = node('td')
    status.append(node('span',bad?'Review':'Valid','flag '+(bad?'warn':'ok')))
    for (const e of r.errors) status.append(node('small',e))
    const day = node('td',r.day)
    day.append(node('small','Line '+r.line))
    row.append(entry,worker,day,code,node('td',r.hours),status)
    if (workspace.role) {
      const titles=['Entry','Worker','Work date','Earning','Hours','Status']
      Array.from(row.cells).forEach((cell,i)=>{ cell.dataset.title=titles[i] })
    }
    $('rows').append(row)
  }
  if (!$('rows').childElementCount) {
    const tr = node('tr'), td = node('td','No entries match your filters.')
    td.colSpan = 6
    tr.append(td)
    $('rows').append(tr)
  }
}

function suggest() {
  const row = missing[$('source').selectedIndex]
  if (!row) return
  const sample = workspace.demo && row.group==='codes' && row.source==='NIGHT'
  $('target').value = sample ? 'SHIFT' : ''
  $('suggestion').textContent = (sample ? 'SHIFT is an example. ' : '') +
    (run.route ? 'Verify this match for open drafts and future imports on this route only.'
               : 'Verify this match for open file drafts and future file imports in this workspace.')
}

function activeDraft() {
  return workspace.runs.find(r=>r.period===run.period && !r.superseded && ['ready','blocked'].includes(r.state))
}

function describeEndpoint(select, details, list) {
  const endpoint=list.find(item=>item.name===select.value)
  details.replaceChildren()
  if (!endpoint) return
  const tail=endpoint.method==='PUT' && !endpoint.path.includes('{') ? '/{batch}' : ''
  details.append(node('b',endpoint.method),node('code',endpoint.path+tail),
    node('span',endpoint.auth==='key'?'API key':endpoint.auth==='oauth2'?'OAuth 2.0':'Bearer token'))
  if (endpoint.receipt) {
    details.append(node('small','Receipt · GET '+endpoint.receipt+'/{batch}'))
  }
}

function showConnectors() {
  const connectors=workspace.connectors
  const showMaps=view!=='work' || workspace.role==='reviewer'
  $('apiHint').hidden = showMaps || !!connectors
  $('apiRoute').hidden = showMaps || !connectors
  $('import').classList.toggle('primary', !connectors || showMaps)
  if (!connectors || showMaps) return
  $('routeTitle').textContent=run?'Next API import':'Import from an API'
  $('apiMode').textContent=workspace.practice?'Practice · Local simulations only':connectors.lab?'Local API lab · Synthetic data':'Local APIs · Synthetic data'
  $('routeHelp').textContent=run
    ? 'These choices apply to the next import. Each run keeps its original route.'
    : 'Choose a route to load a week of time entries. Review and approve the batch before sending it.'
  if (workspace.practice) $('routeHelp').textContent='These examples use fictional API formats and local OAuth tokens. No ADP, UKG or Paycor connection. No money moves.'
  for (const [select,details,list] of [
    [$('apiSource'),$('sourceDetail'),connectors.sources],
    [$('apiTarget'),$('targetDetail'),connectors.targets]
  ]) {
    const previous=select.value
    select.replaceChildren(...list.map(item=>new Option(item.name,item.name)))
    if (list.some(item=>item.name===previous)) select.value=previous
    select.onchange=()=>describeEndpoint(select,details,list)
    select.onchange()
  }
}

function showRun() {
  const state = run.state
  const route = run.route
  $('activeRoute').hidden = !route
  $('activeRoute').querySelector('span').textContent=route ? route.source+' → '+route.target : ''
  $('state').textContent = run.superseded ? 'replaced' : route && state==='delivered' ? 'staged' : state
  $('state').dataset.value = state
  const stage = Object.keys(stages).indexOf(state)
  $('progress').replaceChildren()
  ;['Imported','Mapped','Approved','Staged','Reconciled'].forEach((label,i)=>{
    const done = i<=stage
    const current = !run.superseded && i===stage+1
    const held = current && reviewHeld(run)
    if (current) label=held?'On hold':['Import','Validate','Approve','Stage','Reconcile'][i]
    const li = node('li',label,held?'held':done?'done':current?'current':'')
    li.prepend(node('span',done?'✓':i+1))
    $('progress').append(li)
  })
  const count = run.rows.length
  $('stats').replaceChildren()
  for (const [name,value,css] of [
    ['Entries',count],['Total hours',run.hours],['Valid rows',run.valid,'green'],
    ['Exceptions',count-run.valid,count>run.valid?'amber':'']
  ]) {
    const card = node('div',name,css)
    card.append(node('b',value))
    $('stats').append(card)
  }
  const sftp = run.channel==='sftp'
  const retry = run.attempts > 0
  const available = route && workspace.connectors?.targets.some(t=>t.name===route.target)
  const [heading,hint] = run.superseded
    ? [run.reason || 'Draft replaced','Check the current run before restoring. Approved weeks cannot be replaced.']
    : route && state==='delivered' && !available
      ? ['API unavailable','Restart the console with the original connectors to finish this run.']
    : route && state==='delivered'
      ? [retry?'Check delivery':'Ready to send','Use the original '+route.target+' endpoint. Reconciliation requires a matching receipt for every entry.']
    : route && state==='ready'
      ? ['Ready for approval','Review the hours from '+route.source+' and the payroll mappings for '+route.target+'. Approval locks this week.']
    : route && state==='approved'
      ? ['File locked','Stage the approved file in the local outbox before sending it to '+route.target+'.']
    : route && state==='reconciled'
      ? ['API receipt verified',route.target+' returned a matching receipt for every entry. Review the audit log for details.']
    : run.channel==='manual' && state==='delivered'
      ? ['Receipt needs attention','Check the activity log. Upload a corrected receipt for the same export.']
    : !workspace.demo && state==='delivered' && !sftp
      ? ['Check the receipt','Upload an acceptance CSV or start the local SFTP exchange. The first attempt locks that channel.']
    : sftp && state==='delivered'
      ? ['Awaiting SFTP receipt','Complete the exchange in the command line, then refresh this run. Only the assigned SFTP channel can verify this batch.']
      : stages[state]
  $('step').replaceChildren(node('h2',heading),node('p',hint))
  if (run.digest) $('step').append(node('small','SHA-256 · '+run.digest))
  const unique = new Map(), mapped = new Map()
  for (const row of run.rows) {
    for (const [k,[group,title]] of Object.entries(groups)) {
      if (!row.mapped[k]) unique.set(group+':'+row[k],{group,title,source:row[k]})
      else mapped.set(group+':'+row[k],{group,title,source:row[k],previous:row.mapped[k]})
    }
  }
  missing = [...unique.values()]
  existing = [...mapped.values()]
  $('edit').hidden = !['ready','blocked'].includes(state) || !existing.length || !!run.superseded
  $('edit').open = false
  $('correctionScope').textContent=route
    ? 'Only affected drafts and future imports on this route will change. Approved files stay locked.'
    : 'This updates affected file drafts and future file imports. Approved files stay locked.'
  $('existing').replaceChildren(...existing.map(({title,source,previous},i)=>
    new Option(title+' · '+source+' → '+previous,i)))
  $('replacement').value=''
  $('mapping').hidden = state!=='blocked' || missing.length===0 || !!run.superseded
  $('source').replaceChildren(...missing.map(({source,title},i)=>new Option(title+' · '+source,i)))
  suggest()
  $('approve').hidden = state!=='ready'
  $('deliver').hidden = state!=='approved'
  $('sync').hidden = !available || state!=='delivered'
  $('sync').textContent = retry?'Retry and verify':'Send and verify'
  $('match').hidden = !!route || state!=='delivered' || sftp
  $('ack').hidden = !!route || !workspace.demo || state!=='delivered' || run.channel!=='local'
  const current = activeDraft()
  $('restore').hidden = !run.superseded || !current
  if (run.superseded && current) $('restore').textContent = 'Restore this draft in place of run '+current.id
  $('export').hidden = stage<2
  $('receipt').hidden = state!=='reconciled'
  $('history').replaceChildren(...run.events.slice().reverse().map(e=>{
    const li = node('li',e.text)
    const stamp = new Date(e.time)
    li.append(node('time',isNaN(stamp) ? e.time : stamp.toLocaleString()))
    return li
  }))
  $('sourceCheck').hidden=!run.signoff
  showPayees()
  if (workspace.role) showReview()
  showTable()
}

function assignmentList(id, assignments) {
  $(id).querySelector('ul').replaceChildren(...assignments.map(([source,department,location]) =>
    node('li',(source==='@file'?'CSV file':source)+' · '+department+' / '+location)))
}

function reviewHeld(item) {
  return !!workspace.review_scope && !item.superseded && item.review_covered!==true
}

// A role comes only from the authenticated server snapshot. The two links
// never appear together here. API authorization remains server-side.
function showAccess() {
  const reviewer=workspace.role==='reviewer'
  $('access').hidden=!workspace.role
  $('builder').hidden=$('workflow').hidden=$('import').hidden=reviewer
  if (!workspace.role) return
  $('access').dataset.role=workspace.role
  $('accessRole').textContent=reviewer?'Reviewer':'Preparer'
  $('actor').hidden=!workspace.actor
  $('actor').textContent=workspace.actor || ''
  const scope=workspace.review_scope
  $('maps').hidden=reviewer && !!scope
  $('reviewScope').hidden=!scope
  if (scope) {
    $('reviewScope').querySelector('summary').textContent='Reviewer assignments · '+scope.length
    assignmentList('reviewScope',scope)
    $('accessGuide').textContent=reviewer
      ? 'You see a batch only when every entry matches your assigned source, department and location.'
      : 'Before you submit, the reviewer must cover every department and location for this source.'
  } else {
    $('accessGuide').textContent=reviewer
      ? 'Refresh to see submissions. Check the details, then approve or return each batch.'
      : 'Submit the checked batch to a reviewer. Refresh to see their decision before release.'
  }
  if (!$('refresh').querySelector('span')) $('refresh').append(node('span','Refresh'))
  const pending=workspace.runs.filter(r=>!r.superseded && r.review===(reviewer?'submitted':'returned'))
  const jump=$('openReview')
  jump.hidden=!pending.length
  jump.textContent=reviewer?'Awaiting review · '+pending.length:'Returned · '+pending.length
  jump.onclick=()=>{
    if (busy || !pending.length) return
    const current=pending.findIndex(r=>r.id===run?.id)
    view='work'
    render(pending[(current+1)%pending.length].id)
    $('step').focus()
  }
}

function showReview() {
  const reviewer=workspace.role==='reviewer'
  const held=reviewHeld(run)
  $('coverageHold').hidden=!held
  assignmentList('coverageHold', held ? run.uncovered_assignments.map(pair=>[run.route?.source || '@file', ...pair]) : [])
  const submitted=run.review==='submitted' && !run.superseded
  const returned=run.review==='returned' && !run.superseded
  const payees=run.payee_check?.status
  const recheck=payees==='recheck'
  const ready=run.state==='ready' && (!payees || payees==='matched')
  const decision=!held && submitted && reviewer
  const canSubmit=!held && !run.superseded && !reviewer && !submitted && (ready || recheck)
  $('submitReview').hidden=!canSubmit
  $('approve').hidden=!(decision && ready)
  $('confirmPayees').hidden=!(decision && recheck)
  $('returnReview').hidden=!decision
  $('returnReason').value=''
  if (reviewer) {
    for (const id of ['edit','mapping','restore','deliver','sync','match','ack','export',
                      'pausePayees','payeeActions']) $(id).hidden=true
  }
  $('reviewReason').hidden=!returned
  if (run.superseded) return
  let title, hint
  if (held) {
    for (const id of ['deliver','sync','match','ack','export']) $(id).hidden=true
    title='Submission paused'
    hint='The reviewer needs authority for every entry, even after the payment checks pass.'
    $('state').textContent='review hold'
    $('state').dataset.value='blocked'
  } else if (returned) {
    const option=Array.from($('returnReason').options).find(o=>o.value===run.review_reason)
    $('reviewReason').textContent=option?.textContent || 'Check the review notes in Activity.'
    title=reviewer?'Returned to preparer':'Changes requested'
    hint=reviewer?'Wait for the preparer to check the issue and resubmit.'
      :'Resolve the issue and verify the batch before submitting for review again.'
  } else if (submitted) {
    title=reviewer?(recheck?'Review the correction':'Check this batch'):'Awaiting review'
    hint=reviewer?'Verify hours, mappings and payment references against independent records. Return any discrepancies.'
      :'A reviewer must check this version. Changing the batch will require a fresh submission.'
  } else if (ready || recheck) {
    title=reviewer?'Awaiting submission':recheck?'Submit the correction':'Ready for review'
    hint=reviewer?'The preparer must submit this version before you can decide.'
      :recheck?'The original references match again. A reviewer must reconfirm them before release.'
      :'Check the hours and mappings, then submit this version for independent approval.'
  } else if (reviewer && run.state!=='reconciled') {
    const locked=['approved','delivered'].includes(run.state) && (!payees || payees==='matched')
    title=locked?'Approval recorded':'Awaiting preparation'
    hint=locked?'The preparer manages delivery. Refresh to check for a receipt.'
      :'The preparer must resolve open checks before submitting for review.'
  }
  if (!held && (submitted || returned)) {
    $('state').textContent=run.review_status
    $('state').dataset.value=returned?'blocked':'submitted'
  }
  if (title) {
    $('step').replaceChildren(node('h2',title),node('p',hint))
    if (run.digest) $('step').append(node('small','SHA-256 · '+run.digest))
  }
}

function render(id) {
  const reviewer=workspace.role==='reviewer'
  if (reviewer && (workspace.review_scope || view!=='maps')) view='work'
  showAccess()
  $('tenant').textContent = workspace.tenant
  for (const id of ['work','maps','builder','workflow']) $(id).setAttribute('aria-pressed',view===id)
  $('title').textContent = {work:'Time to payroll',maps:'Mappings',builder:'Connector builder',workflow:'Workflow designer'}[view]
  $('studio').hidden = view!=='builder'
  $('designer').hidden = view!=='workflow'
  if (view==='workflow') showWorkflow()
  $('payrollActions').hidden = view==='builder' || view==='workflow'
  $('crosswalk').hidden = view!=='maps'
  const prev = run?.id
  run = workspace.runs.find(r=>r.id===id) ||
    (reviewer && workspace.runs.find(r=>r.review==='submitted' && !r.superseded)) || workspace.runs[0]
  showConnectors()
  $('welcome').hidden = view!=='work' || !!run || (!reviewer && !!workspace.connectors)
  $('session').hidden = view!=='work' || !run
  const demo = $('demo')
  demo.hidden = reviewer || view!=='work' || !!run || !workspace.demo || !!workspace.connectors
  $('sample').hidden = reviewer || !workspace.demo
  if (reviewer) {
    $('welcome').querySelector('h2').textContent=workspace.review_scope?'No batches in your assignments yet':'No batches yet'
    $('welcome').querySelector('.tag').textContent='Review queue'
    $('welcome').querySelector('p').textContent='When the preparer has submitted a batch, refresh to review its entries and payment checks.'
  } else if (!workspace.demo) {
    $('welcome').querySelector('h2').textContent='Review your first time file.'
    $('welcome').querySelector('.tag').textContent='Custom profile'
    $('welcome').querySelector('p').textContent='Import a synthetic time CSV with the headings defined in your profile. Review the mappings before approving any export.'
  }
  if (!run) $('welcome').firstElementChild.append(demo)
  else document.querySelector('footer').append(demo)
  demo.classList.toggle('primary', !run)
  $('runs').replaceChildren(...workspace.runs.map(r=>{
    let label=r.review_status
    if (r.superseded) label='replaced'
    else if (reviewHeld(r)) label='review hold'
    else if (r.route && label==='delivered') label='staged'
    return new Option('Run '+r.id+(workspace.role?' · To ':' · Week ending ')+r.period+' · '+label, r.id)
  }))
  if (run) {
    $('runs').value = run.id
    if (prev!==run.id) {
      $('search').value=''
      $('filter').value='all'
      document.querySelector('.scroll').scrollTop=0
    }
    showRun()
  }
  if (view==='maps') {
    $('groups').replaceChildren()
    const route=run?.route
    const mapping=route ? workspace.routeMappings?.[route.fingerprint] : workspace.mapping
    $('mappingScope').textContent=route
      ? 'Run '+run.id+' · '+route.source+' → '+route.target
      : 'File imports'
    $('mappingHelp').textContent=route
      ? 'These mappings apply to matching drafts and future imports on this route. Select another run in Payroll runs to see its mappings.'
      : 'These mappings apply to file imports. Open a blocked run to resolve a missing value.'
    if (!mapping) {
      $('mappingHelp').textContent='The mappings for this route are unavailable. Check the active configuration.'
      return
    }
    for (const [group,title] of Object.values(groups)) {
      const section = node('section',undefined,'panel')
      const table = node('table'), header = node('tr')
      header.append(node('th','Source'),node('th','Payroll'))
      table.append(header)
      for (const [k,v] of Object.entries(mapping[group])) {
        const line = node('tr')
        line.append(node('td',k),node('td',v))
        table.append(line)
      }
      const scroll = node('div',undefined,'scroll')
      scroll.append(table)
      section.append(node('h2',title),scroll)
      $('groups').append(section)
    }
  }
}

function fail(message) {
  $('error').hidden=false
  $('error').textContent=message
  $('error').scrollIntoView({block:'nearest'})
}
function lockControls() {
  busy=true
  const active=document.querySelectorAll('button:enabled,input:enabled,select:enabled')
  for (const el of active) el.disabled=true
  return ()=>{
    busy=false
    for (const el of active) el.disabled=false
    builderControls()
  }
}

async function request(op='',body={},download=false) {
  if (busy) return
  const restore=lockControls()
  $('error').hidden=true
  try {
    const headers={Authorization:'Bearer '+token}
    const options={headers}
    if (op && !download) {
      options.method='POST'
      headers['Content-Type']='application/json'
      if (!['import','demo','pull','plan'].includes(op)) Object.assign(body,{id:run.id,version:run.version})
      options.body=JSON.stringify(body)
    }
    const res=await fetch('/api'+(op?'/'+op:''), options)
    if (named && res.status===401) return leaveWorkspace('expired')
    if (res.status===401 || res.status===403) {
      fail(res.status===403 ? 'This action is unavailable for your role. Refresh the workspace.'
        : 'Access expired. Open the private launch URL printed by the server.')
      return
    }
    if (res.ok && download) {
      const ext=download==='audit'?'.md':'.csv'
      save(await res.blob(),'run-'+run.id+'-'+download+ext)
      return
    }
    const data=await res.json()
    if (!res.ok) {
      // Failed receipts also add an audit event and advance the run version.
      if (['approve','submit_review','return_review','sync','begin_payees','confirm_payees','verify_payees','practice_fix','practice_error'].includes(op) || (op==='reconcile' && res.status===400)) {
        const latest=await fetch('/api',{headers:{Authorization:headers.Authorization}})
        if (named && latest.status===401) return leaveWorkspace('expired')
        if (latest.ok) {
          workspace=await latest.json()
          render(run?.id)
        }
      }
      fail(data.error || 'Unable to process request.')
      return
    }
    workspace=data
    if (op) view='work'
    if (['map','correct','restore'].includes(op)) {
      $('search').value=''
      $('filter').value='all'
    }
    render(workspace.selected ?? run?.id)
    if (workspace.role && ['submit_review','return_review','confirm_payees','approve'].includes(op)) $('step').focus()
    if (['pull','plan'].includes(op) && run && window.matchMedia('(max-width: 840px)').matches) {
      $('session').scrollIntoView({block:'start'})
    }
    $('notice').textContent=run?'Run '+run.id+' '+$('state').textContent:'Ready'
    return true
  } catch {
    fail('Could not confirm the current state. Check the local server and refresh before retrying.')
  } finally {
    restore()
  }
}

$('submitReview').onclick=()=>request('submit_review')
$('returnReview').onsubmit=e=>{
  e.preventDefault()
  request('return_review',{reason:$('returnReason').value})
}
$('apiRoute').onsubmit=e=>{
  e.preventDefault()
  request('pull',{source:$('apiSource').value,target:$('apiTarget').value,period:$('apiPeriod').value})
}
for (const id of ['demo','approve','deliver','ack','sync']) $(id).onclick=()=>request(id)
for (const id of ['export','receipt','audit']) $(id).onclick=()=>request(run.id+'/'+id,{},id)
for (const [id,file,op] of [['import','upload','import'],['match','receiptFile','reconcile']]) {
  $(id).onclick=()=>$(file).click()
  $(file).onchange=async e=>{
    const chosen=e.target.files[0]
    e.target.value=''
    if (!chosen) return
    const original=run
    try {
      if (chosen.size>2000000) return fail(op==='reconcile'
        ? 'Choose a receipt up to 1,000,000 characters.'
        : 'Choose a time CSV up to 500,000 characters.')
      const csv=await chosen.text()
      if (run!==original) return fail('The selection changed. Please choose your file again.')
      await request(op,{csv})
    } catch {
      fail('Could not read the selected file.')
    }
  }
}
$('restore').onclick=()=>{
  const current=activeDraft()
  if (current) request('restore',{current:current.id,currentVersion:current.version})
}
$('correction').onsubmit=e=>{
  e.preventDefault()
  const {group,source,previous}=existing[$('existing').selectedIndex]
  request('correct',{group,source,previous,target:$('replacement').value.trim()})
}
$('source').onchange=suggest
$('mapping').onsubmit=e=>{
  e.preventDefault()
  const {group,source}=missing[$('source').selectedIndex]
  request('map',{group,source,target:$('target').value.trim()})
}
$('sample').onclick=()=>{ if(workspace) save(new Blob([workspace.sample],{type:'text/csv'}),'sample-time.csv') }
$('runs').onchange=e=>render(Number(e.target.value))
$('filter').onchange=$('search').oninput=showTable
$('refresh').onclick=()=>request()
// The builder never installs a registry. Its uploads and test results stay separate
// from the active workspace and are discarded on reload.
let designInput = null, registry = null
const sides = ['source','target']
const fileInput = side => $(side==='source'?'specSource':'specTarget')

function builderControls() {
  $('design').disabled = busy || !sides.every(side=>fileInput(side).files.length)
  $('reviewed').disabled = busy || !registry
  $('downloadRegistry').disabled = busy || !registry || !$('reviewed').checked
}

function invalidateDesign(clear) {
  registry = null
  $('reviewed').checked = false
  $('designIssues').hidden = true
  $('recheck').hidden = clear
  if (clear) {
    designInput = null
    $('specReview').hidden = true
    for (const side of sides) $(side+'-fields').replaceChildren()
  }
  builderControls()
}

for (const side of sides) {
  fileInput(side).onchange=()=>{
    invalidateDesign(true)
    $('error').hidden = true
    for (const id of sides) {
      $(id+'File').textContent = fileInput(id).files[0]?.name || 'Select '+id+' JSON'
    }
    $('designStatus').textContent = $('design').disabled ? 'Choose both files to continue.' : 'Ready to analyze'
  }
}

function contractFields(side, endpoint) {
  const section = $(side+'-fields')
  const header = node('div',undefined,'contractName')
  header.append(node('span',side==='source'?'TIME SOURCE':'PAYROLL DESTINATION','eyebrow'),
    node('h3',endpoint.name))
  const details = node('div',undefined,'endpointDetail')
  describeEndpoint({value:endpoint.name},details,[endpoint])
  header.append(details)
  header.append(node('small','127.0.0.1:'+endpoint.port+' · '+endpoint.account+' · '+endpoint.token_env))
  if (side==='target') {
    header.append(node('small','Receipt · GET '+endpoint.receipt_path+'/{batch}'))
  }
  if (endpoint.fields.some(field=>field.suggestion)) {
    header.append(node('p','The local model compares field names with synthetic examples. Confirm each meaning before you use a suggestion.'))
  }
  section.replaceChildren(header)
  for (const field of endpoint.fields) {
    const label = node('label',undefined,'fieldEntry')
    const select = node('select')
    select.name = field.key
    select.setAttribute('aria-label',side+' field for '+field.key)
    select.append(new Option('Choose a field',''), ...field.choices.map(value=>new Option(value,value)))
    select.value = field.wire || ''
    label.classList.toggle('unresolved',!select.value)
    const basis = node('small',field.basis)
    label.append(node('b',field.key),select,basis)
    select.onchange=()=>{
      invalidateDesign(false)
      select.dataset.edited='true'
      label.classList.toggle('unresolved',!select.value)
      basis.textContent = select.value?'Edited':'Needs a match'
      $('designStatus').textContent='Validate your changes before downloading.'
      $('error').hidden=true
    }
    section.append(label)
    if (field.suggestion) {
      const {name, example} = field.suggestion
      const hint = node('div',undefined,'contractName')
      hint.append(node('span','Local model · '+field.key,'eyebrow'),
        node('p',name+' resembles the example '+example+'.'))
      const use = node('button','Use '+name)
      use.type = 'button'
      use.style.whiteSpace = 'normal'
      use.style.maxWidth = '100%'
      use.onclick = ()=>{
        select.value = name
        select.dispatchEvent(new Event('change'))
        select.focus()
      }
      select.addEventListener('change',()=>{hint.hidden = !!select.value})
      hint.append(use)
      section.append(hint)
    }
  }
}

function showDesign(result) {
  const valid = !!result.registry && !result.issues.length
  for (const side of sides) contractFields(side,result[side])
  $('designIssues').replaceChildren(...result.issues.map(issue=>node('li',issue)))
  $('designIssues').hidden = !result.issues.length
  $('recheck').hidden = valid
  $('specReview').hidden=false
  $('designStatus').textContent=valid?'Review the suggested mappings below.':'Resolve the flagged mappings below.'
  registry = valid ? result.registry : null
}

async function analyze(kind) {
  if (kind==='recheck') {
    const overrides = {}
    for (const side of sides) {
      const selected = [...$(side+'-fields').querySelectorAll('select')]
      const blank = selected.find(el=>!el.value)
      if (blank) {
        blank.focus()
        $('designStatus').textContent='Choose a declared field for each mapping.'
        return
      }
      overrides[side] = Object.fromEntries(selected.filter(el=>el.dataset.edited).map(el=>[el.name,el.value]))
    }
    // Keep prior explicit decisions across successive validations.
    for (const side of sides) Object.assign(designInput.overrides[side],overrides[side])
    invalidateDesign(false)
  } else {
    invalidateDesign(true)
    const overrides={source:{},target:{}}
    if (kind==='example' || kind==='suggestions') {
      for (const side of sides) {
        fileInput(side).value=''
        $(side+'File').textContent=side+'.openapi.json · '+(kind==='suggestions'?'Practice':'Example')
      }
      designInput={example:kind==='suggestions'?'suggestions':true,overrides}
    } else {
      const files = sides.map(side=>fileInput(side).files[0])
      if (files.some(file=>!file || !file.size || file.size>500000)) {
        throw new Error('Select two nonempty JSON files of up to 500,000 bytes each.')
      }
      const [source,target] = await Promise.all(files.map(async file=>{
        const raw=await file.arrayBuffer()
        return new TextDecoder('utf-8',{fatal:true}).decode(raw)
      }))
      designInput={source,target,overrides}
    }
  }
  showDesign(await builderPost('design',designInput))
}

async function builderPost(path,body) {
  const res=await fetch('/api/'+path,{
    method:'POST', headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},
    body: JSON.stringify(body)
  })
  if (named && res.status===401) leaveWorkspace('expired')
  if (res.status===401 || res.status===403) {
    throw new Error('Access expired. Open the private launch URL printed by the server.')
  }
  const data=await res.json()
  if (!res.ok) throw new Error(data.error || 'Unable to process request.')
  return data
}

async function proveRoutes() {
  $('proofCases').hidden=true
  $('proofSummary').classList.remove('held')
  $('proofSummary').textContent='Running four isolated tests…'
  const {passed,total,cases}=await builderPost('prove',{})
  $('proofCases').replaceChildren(...cases.map(item=>{
    const line=node('li',item.source+' → '+item.target)
    const done=item.state==='reconciled'
    line.append(node('span',done?item.hours+' h · Reconciled':'Held · '+(item.stage || 'check'),'flag '+(done?'ok':'warn')))
    return line
  }))
  $('proofCases').hidden=false
  $('proofSummary').textContent=passed+' of '+total+' passed'
  $('proofSummary').classList.toggle('held',passed!==total)
}

async function studioAction(kind) {
  if (busy || !workspace) return
  const restore = lockControls()
  $('error').hidden=true
  const proving = kind==='prove'
  try {
    if (proving) await proveRoutes()
    else {
      $('designStatus').textContent='Checking contracts…'
      await analyze(kind)
    }
  } catch (err) {
    if (proving) {
      $('proofSummary').textContent='Lab unavailable'
      $('proofSummary').classList.add('held')
    } else $('designStatus').textContent='Check your specifications and try again.'
    fail(err instanceof TypeError ? 'Check the local server and UTF-8 file encoding.' : err.message)
  } finally {
    restore()
  }
}

$('builderExample').onclick=()=>studioAction('example')
const practice = node('button','Try mapping suggestions')
practice.type = 'button'
practice.onclick = ()=>studioAction('suggestions')
$('builderExample').after(practice)
$('design').onclick=()=>studioAction('files')
$('recheck').onclick=()=>studioAction('recheck')
$('prove').onclick=()=>studioAction('prove')
$('reviewed').onchange=builderControls
$('downloadRegistry').onclick=()=>{
  if (!busy && registry && $('reviewed').checked) {
    save(new Blob([JSON.stringify(registry,null,2)+'\n'],{type:'application/json'}),'connectors.json')
  }
}

$('work').onclick=$('maps').onclick=$('workflow').onclick=$('builder').onclick=e=>{
  if(!workspace) return
  view=e.currentTarget.id
  $('error').hidden=true
  render(run?.id)
}
window.addEventListener('DOMContentLoaded',startWorkspace,{once:true})
