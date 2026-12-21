const practice = document.querySelector('#practice')
const questions = [
  {
    title: 'With schedule(dynamic, 4), who gets the next four iterations?',
    choices: ['The thread with the lowest ID', 'The next thread to request work', 'The next thread in a fixed rotation'],
    key: '1',
    why: 'Each thread requests more work when it finishes. A fixed rotation would describe static scheduling with a chunk size of four.'
  },
  {
    title: 'Which two statements describe schedule(dynamic, 4)?',
    choices: ['A full chunk has four iterations', 'Every thread gets the same number of chunks', 'A thread can request another chunk after finishing one'],
    key: '02',
    why: 'Four sets the chunk size. Threads that finish sooner can take more chunks, so their totals can differ.'
  },
  {title: 'Why might dynamic scheduling help when some iterations take longer than others?',
   why: 'A thread that finishes early can request more work while other threads are still busy. This can reduce idle time.'}
]
const form = practice.querySelector('form')
const feedback = practice.querySelector('#response')
const formats = [...practice.querySelectorAll('.formats button')]
const historyList = practice.querySelector('ol')
const source = practice.querySelector('#source')
const check = form.querySelector('button')
let mode = 0
function present(index) {
  mode = index
  form.querySelector("fieldset").disabled = false
  const q = questions[index]
  formats.forEach((b,i)=>b.setAttribute('aria-pressed',i===index))
  form.querySelector('fieldset').innerHTML = '<legend>'+q.title+'</legend>' +
    (q.choices ? q.choices.map((text,i)=>
      '<label><input name="answer" type="'+(index?'checkbox':'radio')+'" value="'+i+'">'+text+'</label>'
    ).join('') : '<textarea name="answer" aria-label="Your explanation" placeholder="Explain in your own words…" rows="4"></textarea>')
  check.textContent = index===2?'Compare with a sample answer':'Check answer'
  check.disabled = true
  source.hidden = true
  source.open = false
  feedback.textContent = ''
  practice.classList.remove('answered','solved')
  wake()
}
formats.forEach((b,i)=>b.onclick=()=>present(i))
const answer = ()=>new FormData(form).getAll('answer').join('').trim()
form.oninput = ()=>check.disabled = !answer()
form.onsubmit = e=>{
  e.preventDefault()
  if(practice.classList.contains('answered')){
    present(mode)
    form.querySelector('input,textarea').focus()
    return
  }
  if(!answer())return
  const q = questions[mode]
  const written = mode===2, correct = answer()===q.key
  const verdict = written?'Self-review':correct?'Correct':'Review scheduling'
  const note = written?'Sample answer · ':correct?'Correct. ':'Take another look. '+(mode?'A and C are correct. ':'B is correct. ')
  feedback.textContent = note+q.why
  feedback.style.color = written?'#e7eaee':correct?'#68dcaf':'#f5a88e'
  const row = document.createElement('li')
  row.textContent = formats[mode].textContent+' · '+verdict
  historyList.prepend(row)
  historyList.parentNode.hidden = false
  historyList.parentNode.querySelector('summary').textContent = 'Demo attempts ('+historyList.children.length+') · '+verdict
  progressNote.hidden = false
  progressNote.textContent = 'Scheduling · Latest demo attempt · '+verdict
  practice.classList.toggle('solved',correct)
  form.querySelector('fieldset').disabled = true
  source.hidden = false
  practice.classList.add('answered')
  check.textContent = 'Try again'
  wake()
  if(feedback.getBoundingClientRect().bottom>innerHeight-60)check.scrollIntoView({block:'center'})
}
