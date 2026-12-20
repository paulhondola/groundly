const $=s=>document.querySelector(s)
const paths={
  Library:[
    [0,1,'Open the library','The page asks Core for the list of subjects.'],
    [1,2,'Read course records','Core reads the local catalog. No model is needed.'],
    [2,1,'Collect subjects','Core receives the saved course information.'],
    [1,0,'Display courses','The page can show the library while RAG stays off.']],
  Index:[
    [0,1,'Request indexing','Core records an indexing job for this course.'],
    [1,3,'Wake the worker','The supervisor starts RAG on demand. A worker already running can be reused.'],
    [3,4,'Build the index','RAG extracts text, including OCR when needed, and stores chunks and embeddings.'],
    [3,1,'Report completion','Core updates the job. The worker can stay available until its idle timeout.']],
  Search:[
    [0,1,'Send the question','The study page asks Core to search this course for a passage about scheduling.'],
    [1,3,'Route to RAG','Core starts the retrieval service if needed and passes it the query.'],
    [3,4,'Search the index','RAG searches the lecture index and combines keyword, dense and sparse rankings.'],
    [3,1,'Return evidence','RAG returns ranked passages and their file and page locations.'],
    [1,0,'Show sources','The student can inspect the passages alongside their source locations.']],
  Idle:[
    [1,3,'Reach idle timeout','With no work running, the supervisor can stop the idle worker.'],
    [3,3,'Release models','The RAG process exits. Its model memory can be reclaimed.'],
    [1,1,'Keep Core available','The page still works. A later search can start RAG again.']]
}
const nodes=[[108,105,'Study page'],[308,105,'Core'],[510,105,'Catalog'],[308,316,'RAG'],[510,316,'Index']]
let task='Search',step=0,timer=null
const reduced=matchMedia('(prefers-reduced-motion: reduce)')
const buttons=Object.keys(paths).map(name=>{
  const b=document.createElement('button')
  b.textContent=name
  b.onclick=()=>{stop();task=name;step=0;render()}
  $('#actions').append(b)
  return b
})
function stop(){clearInterval(timer);timer=null}
function advance(){step=(step+1)%paths[task].length;render()}
function focusPlan(){
  if(innerWidth<=850)document.querySelector('.plan').scrollIntoView({block:'start',behavior:reduced.matches?'instant':'smooth'})
}
$('#next').onclick=()=>{stop();advance();focusPlan()}
$('#play').onclick=()=>{
  if(timer)stop()
  else{focusPlan();if(step===paths[task].length-1)step=0
    timer=setInterval(()=>{if(step===paths[task].length-1){stop();render()}else advance()},2600)}
  render()
}
function render(){
  const list=paths[task],[from,to,label,note]=list[step]
  const offline=task==='Idle'&&step>0
  buttons.forEach(b=>b.setAttribute('aria-pressed',b.textContent===task))
  $('#play').textContent=timer?'Pause':step===list.length-1?'Replay trace':'Play trace'
  $('#next').textContent=step===list.length-1?'First step ↺':'Next step →'
  $('#count').textContent=task+'　/　0'+(step+1)+' of 0'+list.length
  $('#explain').textContent=note
  if($('#steps').dataset.task!==task){
    $('#steps').replaceChildren()
    $('#steps').dataset.task=task
    list.forEach((entry,i)=>{
      const b=document.createElement('button')
      b.innerHTML='<b>0'+(i+1)+'</b>'+entry[2]
      b.onclick=()=>{stop();step=i;render()}
      $('#steps').append(b)
    })
  }
  Array.from($('#steps').children).forEach((b,i)=>b.setAttribute('aria-current',i===step))
  let svg='<rect x="213" y="224" width="388" height="201" rx="14" fill="#11151b" fill-opacity=".72" stroke="#505966" stroke-dasharray="4 6"/><g fill="#a9b3c0" font-size="16"><text x="35" y="37">01 / LOCALHOST</text><text x="232" y="252">02 / RETRIEVAL</text><text x="32" y="324">Worker</text><text x="32" y="350">'+(offline||task==='Library'?'Off':task==='Idle'?'Idle':step===0?'On demand':'Running')+'</text></g>'
  for(const [a,b] of [[0,1],[1,2],[1,3],[3,4]]){
    const lit=(a===from&&b===to)||(a===to&&b===from)
    const [x,y]=nodes[lit?from:a],[u,v]=nodes[lit?to:b]
    const path='M'+x+' '+y+' L'+u+' '+v
    svg+='<path d="'+path+'" stroke="'+(lit?'#b8c0ce':'#424b56')+'" stroke-width="1.5" stroke-dasharray="'+(lit?'0':'4 6')+'"/>'
    if(lit&&!reduced.matches)for(let k=0;k<6;k++)svg+='<circle r="'+(3.8-.44*k)+'" fill="#e7eaee"><animateMotion dur="2.4s" begin="'+(-1.3+.06*k)+'s" repeatCount="indefinite" path="'+path+'"/></circle>'
    if(lit)svg+='<path d="M-5 -6 L2 0 L-5 6" transform="translate('+((x+u)/2)+' '+((y+v)/2)+') rotate('+(Math.atan2(v-y,u-x)*180/Math.PI)+')" fill="none" stroke="#e7eaee" stroke-width="2"/>'
  }
  nodes.forEach(([x,y,name],i)=>{
    const lit=(from===i||to===i)&&!(offline&&i===3)
    svg+='<g transform="translate('+x+' '+y+')"><circle r="49" fill="#0b0d10" stroke="'+(lit?'#c5ceda':'#414955')+'"/>'
    for(let j=0;j<125;j++){
      const dy=j/62-1,rad=Math.sqrt(1-dy*dy),angle=j*2.39996,z=Math.cos(angle)*rad
      svg+='<circle cx="'+(Math.sin(angle)*rad*41)+'" cy="'+dy*41+'" r="'+(1.7+.72*z)+'" opacity="'+(lit?.63+.35*z:.18)+'" fill="#e7eaee"/>'
    }
    svg+='<text text-anchor="middle" y="77" font-family="G,Arial" font-size="21" fill="'+(lit?'white':'#a3abb7')+'">'+name+'</text></g>'
  })
  $('#diagram').innerHTML=svg
  $('#diagram').setAttribute('aria-label',label+'. '+note)
}
render()
