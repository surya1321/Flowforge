'use strict'

function showPayees() {
  const check=run.payee_check
  const box=$('payees')
  box.hidden=!check || !!run.superseded
  if (box.hidden) return
  const ready=run.state==='ready'
  const matched=check.status==='matched'
  const held=check.status==='held'
  const locked=['approved','delivered'].includes(run.state) && !run.attempts &&
    !['sftp','manual'].includes(run.channel)
  const recheck=check.status==='recheck'
  const title=recheck?'Confirm the corrected file':held?'Payment details on hold':matched?'Payee references matched':'Verify payment details'
  box.dataset.status=check.status
  $('payeeTitle').textContent=title
  $('payeeAdvice').textContent=held
    ? 'Stop and verify the change using a trusted contact already on file. Obtain a corrected file. Never guess a bank reference.'
    : matched?'All references match the local list. This does not verify bank ownership or transfer money.'
    : 'Compare one row per worker with the trusted list. Test references only. Never upload real bank details.'
  $('payeeIssues').replaceChildren(...check.issues.map(issue=>node('li',issue)))
  if (check.count>check.issues.length) $('payeeIssues').append(node('li','More issues remain. Check the entire file.'))
  $('pausePayees').hidden=!(locked && matched)
  $('confirmPayees').hidden=!(locked && recheck)
  $('payeeActions').hidden=!(ready || (locked && !matched))
  $('practiceButtons').hidden=!workspace.practice
  if (!matched && (ready || locked)) {
    $('state').textContent=held?'payment hold':'payee review'
    $('state').dataset.value='blocked'
    $('step').replaceChildren(node('h2', locked?'Release paused':'Approval paused'),
      node('p',recheck?'The references match again. Independently confirm the original instructions before release.'
        :'Verify the client file before continuing.'))
    for (const id of ['approve','deliver','sync','match','ack','export']) $(id).hidden=true
  }
}

$('pausePayees').onclick=()=>request('begin_payees')
$('confirmPayees').onclick=()=>request('confirm_payees')
$('practiceError').onclick=()=>request('practice_error')
$('practiceFix').onclick=()=>request('practice_fix')
$('choosePayees').onclick=()=>$('payeeFile').click()
$('payeeFile').onchange=async e=>{
  const file=e.target.files[0], original=run
  e.target.value=''
  if (!file) return
  try {
    $('approve').hidden=true
    if (!await request('begin_payees')) return
    if (run.id!==original.id || run.version!==original.version+1) return fail('Check the latest run.')
    const pending=run
    const text=file.size>500000?'':await file.text()
    const csv=text.includes('\0')?'':text
    if (pending!==run) return fail('Run changed. Select the client file again.')
    await request('verify_payees',{csv})
  } catch {
    fail('Could not read this file. Stop and verify the current instructions.')
  }
}
