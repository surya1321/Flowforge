'use strict'

// Only endpoint selections are editable. The server owns each payroll transition.
const showWorkflow = (() => {
  const names = {sources:'Time source', targets:'Payroll destination'}
  const slots = {sources:'flowFrom',targets:'flowTo'}
  const icons = {
    sources:'M12 2a10 10 0 1 0 .01 0 M12 6v6l4 2',
    targets:'M3 9h18L12 3 3 9 M5 12v6m7-6v6m7-6v6M3 21h18',
    map:'M4 6h16l-4-4m4 4-4 4M20 18H4l4-4m-4 4 4 4',
    review:'M6 10V8a6 6 0 0 1 12 0v2M4 10h16v11H4z M12 14v3',
    verify:'M5 3h14v18l-4-2-3 2-3-2-4 2z M8 10l3 3 5-5'
  }
  const selected = {sources:'',targets:''}
  let dragged, saved = []

  function icon(type) {
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg')
    svg.setAttribute('viewBox','0 0 24 24')
    svg.setAttribute('aria-hidden','true')
    const path=document.createElementNS(svg.namespaceURI,'path')
    path.setAttribute('d',icons[type])
    svg.append(path)
    return svg
  }

  function step(slot, kind, title, detail) {
    const item=$(slot)
    const label=node('div')
    label.append(node('b',title),node('small',detail))
    item.replaceChildren(icon(kind),label)
  }
  step('flowMap','map','Map & validate','Hours, codes and sign-off')

  const lookup=group=>workspace.connectors[group].find(e=>e.name===selected[group])
  const pairLabel=pair=>pair.sources+' → '+pair.targets
  // Scope browser preferences by tenant and displayed contracts. No dates,
  // credentials, worker data or approvals belong in a workflow template.
  const storageKey=()=>'flow-workflows-v1:'+workspace.tenant+(
    workspace.practice ? ':practice' : workspace.connectors.lab ? ':lab' : ':configured')
  function signature(group, name) {
    const api=workspace.connectors[group].find(e=>e.name===name)
    return api && JSON.stringify([workspace.connectors.lab,api.method,api.path,api.receipt,api.auth])
  }
  function valid(pair) {
    return pair && typeof pair==='object' && Object.keys(names).every(group=>
      typeof pair[group]==='string' && typeof pair[group+'Spec']==='string'
      && pair[group+'Spec']===signature(group,pair[group]))
  }
  function load() {
    try {
      const items=JSON.parse(localStorage.getItem(storageKey()) || '[]')
      if (!Array.isArray(items) || items.length>100) throw Error()
      saved=items.filter(valid)
      $('flowSave').title='Saved in this browser for this workspace and local address.'
      return true
    } catch {
      saved=[]
      $('flowSave').title='Browser storage unavailable.'
      return false
    }
  }
  function write(items) {
    try {
      if (items.length>100) return announce('Up to 100 routes can be saved in this browser.')
      localStorage.setItem(storageKey(), JSON.stringify(items))
      return true
    } catch {
      announce('Could not save in this browser. You can still import for review.')
      return false
    }
  }

  function announce(text) { $('flowHint').textContent=text }

  function existingRun() {
    const week=$('flowWeek').value
    return workspace.runs.find(r=>r.period===week && !r.superseded &&
      r.route?.source===selected.sources && r.route.target===selected.targets)
  }

  function action() {
    const current=existingRun()
    const verified=current?.state==='reconciled'
    const approved=current && ['approved','delivered','reconciled'].includes(current.state)
    const check=current?.payee_check
    const hold=check?.status==='held'
    const needsCheck=check && check.status!=='matched'
    const review=current?.review==='submitted' ? 'Awaiting review'
      : current?.review==='returned' ? 'Returned to preparer'
      : hold ? 'Payment hold · Check references'
      : needsCheck || (!current && workspace.practice) ? 'Verify payees before release'
      : approved ? 'Approved and locked'
      : 'Review and lock the batch'
    step('flowReview','review','Human approval',review)
    $('flowReview').classList.toggle('paymentHold',hold || current?.review==='returned')
    step('flowVerify','verify','Reconcile',verified?'Matched · '+current.hours+' h':'Match every receipt line')
    $('flowImport').disabled=!lookup('sources') || !lookup('targets') || !$('flowWeek').value
    $('flowImport').textContent=current?'Open run '+current.id:'Import for review'
    $('flowAction').textContent=hold ? 'Payment details on hold. Open this run to check the client file.'
      : verified ? 'Receipt verified. Open the completed run to see its audit history.'
      : current ? 'Already imported. Resume this week without creating another draft.'
      : 'Import a draft only. Approval and sending are separate steps.'
  }

  function paint() {
    for (const group of Object.keys(names)) {
      const slot=slots[group], endpoint=lookup(group)
      $(slot).classList.toggle('empty',!endpoint)
      step(slot,group,endpoint?.name || 'Add '+(group==='sources'?'source':'destination'),
        endpoint ? endpoint.method+' '+endpoint.path+(endpoint.method==='PUT'?'/{batch}':'') : names[group])
      for (const choice of document.querySelectorAll('#designer [data-group="'+group+'"]')) {
        choice.setAttribute('aria-pressed',choice.value===selected[group])
      }
    }
    const stored=load()
    const options=$('flowSaved')
    options.replaceChildren(new Option('Saved workflows',''),
      ...saved.map((pair,i)=>new Option(pairLabel(pair),String(i))))
    const i=saved.findIndex(pair=>pairLabel(pair)===pairLabel(selected))
    options.value=i<0?'':String(i)
    options.disabled=!saved.length
    $('flowSave').disabled=i>=0 || !stored || !lookup('sources') || !lookup('targets')
    $('flowDelete').hidden=i<0
    $('flowSave').hidden=i>=0
    const target=lookup('targets')
    announce(!stored ? 'Browser storage unavailable. You can still import for review.'
      : target && lookup('sources') ? 'Receipt · GET '+target.receipt+'/{batch}'
      : 'Choose a time source and payroll destination. Safety steps stay in place.')
    action()
  }

  function select(group,name) {
    if (busy) return
    selected[group]=name
    $('error').hidden=true
    paint()
    announce(names[group]+' set to '+name+'. '+$('flowHint').textContent)
  }

  function palette(group,container) {
    $(container).replaceChildren(...workspace.connectors[group].map(api=>{
      const choice=node('button')
      choice.draggable=true
      choice.dataset.group=group
      choice.value=api.name
      choice.setAttribute('aria-label','Use '+api.name+' as '+names[group].toLowerCase())
      choice.append(icon(group),node('span',api.name),node('span','⠿','flowGrip'))
      choice.onclick=()=>select(group,api.name)
      choice.ondragstart=e=>{
        if (busy) return e.preventDefault()
        dragged={group,name:api.name}
        e.dataTransfer.effectAllowed='copy'
        e.dataTransfer.setData('text/plain',api.name)
        $(slots[group]).classList.add('dropReady')
      }
      choice.ondragend=()=>{
        dragged=null
        $(slots[group]).classList.remove('dropReady')
      }
      return choice
    }))
    const slot=$(slots[group])
    slot.ondragover=e=>{
      if (dragged?.group!==group) return
      e.preventDefault()
      e.dataTransfer.dropEffect='copy'
    }
    slot.ondrop=e=>{
      e.preventDefault()
      if (dragged?.group===group) select(group,dragged.name)
    }
  }

  $('flowSaved').onchange=e=>{
    $('error').hidden=true
    const pair=saved[e.target.value]
    selected.sources=valid(pair)?pair.sources:''
    selected.targets=valid(pair)?pair.targets:''
    paint()
  }

  $('flowSave').onclick=()=>{
    if (!lookup('sources') || !lookup('targets') || !load()) return
    const pair={...selected}
    for (const group of Object.keys(names)) pair[group+'Spec']=signature(group,selected[group])
    if (!saved.some(p=>pairLabel(p)===pairLabel(pair)) && !write([...saved,pair])) return
    paint()
    announce('Saved '+pairLabel(pair)+' in this browser. Choose a week each time.')
  }

  $('flowDelete').onclick=()=>{
    if (!load() || !write(saved.filter(p=>pairLabel(p)!==pairLabel(selected)))) return
    paint()
    announce('Saved workflow removed. Payroll runs are unchanged.')
  }

  $('flowWeek').oninput=()=>{
    $('error').hidden=true
    action()
  }
  $('flowStart').onsubmit=e=>{
    e.preventDefault()
    if (busy || !lookup('sources') || !lookup('targets') || !$('flowWeek').value) return
    const current=existingRun()
    $('apiPeriod').value=$('flowWeek').value
    $('apiSource').value=selected.sources
    $('apiTarget').value=selected.targets
    if (current) {
      view='work'
      $('error').hidden=true
      render(current.id)
      $('session').scrollIntoView({block:'start'})
    } else {
      request('plan',{source:selected.sources,target:selected.targets,period:$('flowWeek').value})
    }
  }

  return function() {
    $('flowUnavailable').hidden=!!workspace.connectors
    $('flowEditor').hidden=!workspace.connectors
    if (!workspace.connectors) return
    if (!$('flowWeek').value) $('flowWeek').value=$('apiPeriod').value
    palette('sources','flowSources')
    palette('targets','flowTargets')
    paint()
  }
})()
