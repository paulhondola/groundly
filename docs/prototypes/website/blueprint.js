const $=s=>document.querySelector(s)
const core='apps/server/src/groundly_server/',rag='services/rag/src/groundly_rag/'
const nodes=[
 ['CLI','Client','Terminal commands use the Python HTTP client. They ask Core to run operations and never load a model locally.','apps/cli/src/groundly_cli/app.py'],
 ['Study page','Client','The browser shows your subjects, course outline and practice history. It sends requests to the same server as the CLI.','apps/web/src/routes/+page.svelte'],
 ['MCP','Agent interface','Agents call tools on Core’s /mcp endpoint. For agents using standard input and output, a small relay forwards requests without holding course data.',core+'hosts/mcp.py'],
 ['Jobs','Core module','The job manager queues indexing work and records its status. A restart can mark unfinished work as interrupted.',core+'modules/jobs/application.py'],
 ['Core','Local server','Core routes requests to application handlers. It owns the study rules and reaches model workers through private interfaces.',core+'infra/mediation.py'],
 ['Catalog','Core data','Subject records link course names to sources. Listing courses does not require the retrieval model.',core+'modules/subjects/application.py'],
 ['Supervisor','Core infrastructure','Core starts RAG on first use. Concurrent callers share the same startup. The supervisor stops idle workers so their model memory can be released.',core+'infra/supervisor.py'],
 ['RAG','Private worker','This separate process handles extraction, indexing and search. Core calls it on a private loopback port. Its internal components are shown below.',rag+'app.py'],
 ['Index','RAG storage','The local index stores chunks and per-channel search data. RAG reads the ranked candidates together inside a single snapshot.',rag+'index_store.py'],
 ['Extraction','RAG · OCR','Extraction turns course files into text with source locations. Scanned pages can require OCR. Extraction runs under RAG, outside the Core process.',rag+'extraction/extract.py'],
 ['Embeddings','RAG · Model','The embedding model encodes passages and queries into dense and sparse representations for comparison.',rag+'embedder.py'],
 ['Retrieval','RAG · Ranking','Ranked candidates from different channels are combined using reciprocal rank fusion. An optional reranker can refine the order.',rag+'retrieval.py']
]
const edges=[
 [0,4,'HTTP via the Python client'],[1,4,'HTTP requests and responses'],[2,4,'Tool calls through /mcp'],
 [4,3,'Submit jobs and read status'],[4,5,'Read subjects and sources'],[4,6,'Manage worker lifetime'],
 [6,7,'Start or stop the process'],[4,7,'Private HTTP · requests and results'],
 [7,8,'Read and write indexed chunks'],[7,9,'Extract text and page locations'],
 [7,10,'Encode documents and queries'],[7,11,'Run the search pipeline'],[11,8,'Fetch candidates by channel'],[11,10,'Encode the query']
]
const paths={
 Library:[[1,4,'Request subjects'],[4,5,'Read the catalog'],[5,4,'Return courses'],[4,1,'Display the library']],
 Index:[[0,4,'Request indexing'],[4,3,'Queue the job'],[4,6,'Ensure a worker is available'],[6,7,'Start RAG if needed'],[4,7,'Send the indexing request'],[7,9,'Read the lecture'],[7,10,'Encode the chunks'],[7,8,'Write the index'],[7,4,'Report the result'],[4,3,'Record completion']],
 Search:[[1,4,'Send a question'],[4,7,'Query a running worker'],[7,11,'Start retrieval'],[11,10,'Encode the question'],[11,8,'Read candidate passages'],[11,7,'Combine the rankings'],[7,4,'Return cited passages'],[4,1,'Display the evidence']],
 Idle:[[4,6,'Check the idle timeout'],[6,7,'Stop the idle worker'],[6,4,'Keep Core available']]
}
const messages={
 Library:['The browser requests the subject list over HTTP.','Core reads saved course names and source information.','The catalog supplies subject records without starting a model.','Core returns the list for display in the browser.'],
 Index:['The CLI sends the selected subject to Core over HTTP.','The job manager records the indexing request.','Core asks the supervisor for a running worker.','If the worker is off, the supervisor launches it and waits until it is ready.','Core sends the indexing request to the private RAG endpoint.','Extraction reads the files and returns text with page locations.','The worker splits the text into chunks and encodes them for search.','RAG stores the chunks and search representations locally.','The worker reports the indexing outcome to Core.','Core updates the saved job status.'],
 Search:['The browser sends the course and search terms to Core.','Core passes the query to RAG over private HTTP. This example starts with a running worker.','RAG starts a search scoped to the selected course.','The query becomes dense and sparse representations.','Each search channel retrieves candidates from the same index snapshot.','Reciprocal rank fusion combines the lists before optional reranking.','The worker returns passages with filenames and source locations.','The browser displays evidence the student can check against the lecture.'],
 Idle:['The supervisor checks whether the worker has been idle long enough.','With no active requests, the supervisor stops RAG. The operating system can reclaim its memory.','Core stays available. A later model request can start a fresh worker.']
}
const spec='docs/superpowers/specs/2026-12-09-v2-architecture-design.md'
nodes.push(
 ['ACP bridge','Planned · Phase 8','The bridge would manage agent sessions and forward scoped tool calls to Core. Agent credentials stay with the agent.',spec],
 ['Sandbox VM','Design option','A VM could isolate the agent process. The plan requires isolation but leaves the mechanism platform-dependent. Running student code is separate future work.',spec],
 ['OCR adapters','Research plan','Compare alternative OCR engines against the current Docling and RapidOCR path while holding the source pages fixed.',spec]
)
edges.push([4,12,'Planned · Start a scoped run'],[12,13,'Proposed · Isolated agent session'],[9,14,'Proposed · Compare readers'])
const internals=[
 [['Parse command','The CLI turns the selected command into a request.'],['Python client → HTTP',4]],
 [['Subject list','Load available courses from Core.'],['Topic map','Browse the outline and filter topics.'],['Submit answers',4]],
 [['HTTP /mcp','Agents with HTTP support connect to Core directly.'],['Stdio relay','The relay forwards tool calls without loading models.'],['Dispatch tool',4]],
 [['Queue','Record incoming indexing jobs.'],['Run','Serialize indexing in the index lane.'],['Finish','Record completion, cancellation or interruption.']],
 [['HTTP · MCP','Both entry points dispatch application requests.'],['Mediary','Handlers own the study rules. Ports isolate them from adapters.'],['Jobs',3],['RAG client',7]],
 [['Subject records','Each subject has its own identity and display title.'],['Linked sources','Groundly reads the folders you link without editing them.']],
 [['On demand','Concurrent callers share a worker startup.'],['Worker lifetime',7],['Idle timeout','Stop the worker when no work remains.']],
 [['01  Extract · OCR',9],['02  Chunk → embed',10],['03  Store chunks',8],['Search → fuse → rerank',11]],
 [['Revision check','Indexed chunks belong to a scanned revision.'],['SQLite · index.db','Search data is separate from the course records.'],['Ranked candidates',11]],
 [['Verify snapshot','Stage a consistent copy of the input file.'],['Check extraction cache','Reuse a valid extraction when possible.'],['Docling · RapidOCR','The extraction process reads pages and uses RapidOCR for scanned text.'],['Compare OCR adapters',14]],
 [['Page-local chunks','The pipeline splits extracted text before embedding. Chunks retain page locations.'],['BGE-M3','Generate dense vectors and sparse term weights.'],['Write vectors',8]],
 [['Encode query',10],['Dense · sparse · BM25',8],['Reciprocal rank fusion','Sum 1 / (60 + rank) across the lists to combine results.'],['Optional reranker','A cross-encoder can rescore the fused candidates.']],
 [['Agent profiles','Planned agent discovery and model selection.'],['Per-run token','The bridge would hold a short-lived token scoped to one subject and allowed tools.'],['Isolated launch',13],['Forward MCP calls',4]],
 [['Isolated process','The agent would run outside the student’s home and course folders.'],['Scoped tool channel',12],['Code runner · future','Student submissions would require separate execution limits and a dedicated runner.']],
 [['Granite-Docling','Proposed alternative reader for comparison.'],['MinerU','Proposed optional research adapter.'],['Extraction boundary',9]]
]
const coords=[[156,112],[430,112],[704,112],[156,350],[430,350],[704,350],[156,594],[430,594],[704,594],[156,830],[430,830],[704,830],[1000,195],[1000,435],[156,1070]]
const reduced=matchMedia('(prefers-reduced-motion: reduce)')
let selected=7,task='Search',step=0,timer=null,inspect=true,detail=null
const board=$('#board'),world=$('#world')
let cx=430,cy=460,zoom=1,animation=0
function paint(){
 const left=board.clientWidth/2-cx*zoom,top=board.clientHeight/2-cy*zoom
 world.style.transform='translate('+left+'px,'+top+'px) scale('+zoom+')'
 world.classList.toggle('deep',zoom>=1.04)
 const pitch=28*2**(Math.log2(zoom)%1)
 board.style.backgroundSize=pitch+'px '+pitch+'px'
 board.style.backgroundPosition=left+'px '+top+'px'
 $('#scale').value=Math.round(zoom*100)+'%'
}
function fly(x,y,k){
 cancelAnimationFrame(animation)
 const sx=cx,sy=cy,sz=zoom,start=performance.now()
 function frame(time){
 const f=reduced.matches?1:Math.min(1,(time-start)/480),a=f*f*(3-2*f)
 cx=sx+(x-sx)*a;cy=sy+(y-sy)*a;zoom=sz+(k-sz)*a;paint()
 if(f<1)animation=requestAnimationFrame(frame)
 }
 animation=requestAnimationFrame(frame)
}
function fit(all=true){
 fly(all?570:430,all?590:473,Math.min(board.clientWidth/(all?1170:876),(board.clientHeight-94)/(all?1180:950)))
}
function stop(){clearInterval(timer);timer=null}
function choose(i,part=null){
 stop();inspect=true;selected=i;detail=part;render()
 fly(...coords[i],Math.max(1.09,Math.min(1.65,board.clientWidth/282)))
}
function trace(i){
 step=i;inspect=false;detail=null;selected=paths[task][step][1];render()
 const [a,b]=paths[task][step], [x,y]=coords[a],[u,v]=coords[b]
 fly((x+u)/2,(y+v)/2,Math.min(.96,board.clientWidth/(Math.abs(x-u)+244),(board.clientHeight-100)/(Math.abs(y-v)+168)))
}
function next(){trace((step+1)%paths[task].length)}
function btn(parent,title,action){
 const el=document.createElement('button');el.textContent=title;el.onclick=action;$(parent).append(el);return el
}
const controls=['Explore',...Object.keys(paths)].map(name=>btn('#actions',name,()=>{
 stop()
 if(name==='Explore'){inspect=true;detail=null;selected=4;render();fit(false)}
 else{task=name;trace(0)}
}))
const icons=nodes.map(([name],i)=>{
 const [x,y]=coords[i],unit=document.createElement('div')
 unit.className='unit'+(i>=12?' future':'')
 unit.style.left=x+'px';unit.style.top=y+'px'
 $('#nodes').append(unit)
 const b=document.createElement('button');b.className='orb';b.onclick=()=>choose(i)
 unit.append(b)
 let dots=''
 for(let j=0;j<100;j++){
   const v=(j+.5)/50-1,r=Math.sqrt(1-v*v),z=Math.cos(j*2.4)*r
   dots+='<circle cx="'+(Math.sin(j*2.4)*r*38)+'" cy="'+(v*38)+'" r="'+(1.95+.85*z)+'" opacity="'+(.6+.38*z)+'"/>'
 }
 b.setAttribute('aria-label','Inspect '+name)
 b.innerHTML='<svg viewBox="-50 -50 100 100" aria-hidden="true"><circle class="edge" r="48" stroke="#525d6d" fill="#0b0d10"/><g class="dots" fill="#e7eaee">'+dots+'</g></svg><span>'+name+'</span>'
 const inside=document.createElement('div');inside.className='inside';unit.append(inside)
 for(const [text,info] of internals[i]){
   const link=document.createElement('button');link.textContent=text
   const target=typeof info==='number'
   if(target)link.className='target'
   link.onclick=()=>target?choose(info):choose(i,info)
   inside.append(link)
 }
 return b
})
function wires(){
 const [from,to]=paths[task][step]
 let svg=''
 for(const [x,y,w,h,title,future] of [[15,-12,830,226,'01   CLIENTS & TOOLS'],[15,224,830,230,'02   CORE'],[876,55,248,492,'PLANNED · ACP',true],[15,944,282,234,'FUTURE · OCR',true]]){
   svg+='<rect x="'+x+'" y="'+y+'" width="'+w+'" height="'+h+'" rx="18" stroke="#424c5c" fill="#121921" fill-opacity=".4" stroke-dasharray="'+(future?'8 7':'0')+'"/><text x="'+(x+16)+'" y="'+(y+28)+'" fill="#a8b1c0">'+title+'</text>'
 }
 svg+='<path d="M25 454V695H284V454" stroke="#475365" fill="#10151c"/><path d="M300 468H845V933H15V705H300Z" fill="#10151c" fill-opacity=".55" stroke="#525d6d"/><text x="321" y="494" fill="#a6aeba">03   RAG SERVICE</text>'
 for(let [a,b] of edges){
  const lit=inspect?a===selected||b===selected:(from===a&&to===b)||(from===b&&to===a)
  if(!inspect&&b===from&&lit)[a,b]=[b,a]
  const [x,y]=coords[a],[u,v]=coords[b],path=a===4&&b===12?'M430 336 V218 H870 L1000 181':'M'+x+' '+(y-14)+' L'+u+' '+(v-14)
  svg+='<path fill="none" d="'+path+'" stroke="'+(lit?'#b8c2cd':'#3b434f')+'" stroke-width="'+(lit?1.9:1.2)+'" stroke-dasharray="'+(([a,b].includes(6)||Math.max(a,b)>=12)?'5 6':'0')+'"/>'
  if(lit&&!inspect)svg+='<path d="M-7 -7 L2 0 L-7 7" transform="translate('+((x+u)/2)+' '+((y+v)/2-14)+') rotate('+(Math.atan2(v-y,u-x)*180/Math.PI)+')" fill="none" stroke="white" stroke-width="2.5"/>'
  if(lit&&!reduced.matches)for(let k=0;k<4;k++)svg+='<circle r="'+(4-k*.68)+'" fill="white"><animateMotion dur="3s" begin="'+(-1.5+k*.07)+'s" repeatCount="indefinite" path="'+path+'" '+(inspect?'keyPoints="0;1;0" keyTimes="0;.5;1" calcMode="linear"':'')+'/></circle>'
 }
 $('#wires').innerHTML=svg
}
function render(){
 const list=paths[task],[from,to,label]=list[step], [name,kind,desc,file]=nodes[selected]
 const near=edges.filter(([a,b])=>a===selected||b===selected)
 controls.forEach(b=>b.setAttribute('aria-pressed',b.textContent===(inspect?'Explore':task)))
 icons.forEach((b,i)=>{
   b.setAttribute('aria-pressed',selected===i)
   b.parentElement.classList.toggle('chosen',selected===i)
   b.parentElement.classList.toggle('near',inspect?near.some(([a,c])=>i===a||i===c):i===from)
   Array.from(b.parentElement.lastChild.children).forEach((el,j)=>el.classList.toggle('on',selected===i&&detail===internals[i][j][1]))
   b.classList.toggle('near',inspect?near.some(([a,c])=>i===a||i===c):i===from)
 })
 wires()
 $('#reading').innerHTML='<small>'+(inspect?kind:task+'　/　'+(step+1)+' of '+list.length)+'</small><h2>'+(inspect?name:label)+'</h2><p>'+(inspect?desc:nodes[from][0]+' → '+nodes[to][0]+'<br>'+messages[task][step])+'</p>'
 if(detail)$('#reading').innerHTML+='<p class="detail">'+detail+'</p>'
 $('#inspector').scrollTop=0
 const panel=$('#connections')
 panel.innerHTML='<small>'+(inspect?'Connections':'Request steps')+'</small>'
 if(inspect){
   for(const [a,b,note] of near){
     const i=a===selected?b:a
     const link=btn('#connections',nodes[i][0],()=>choose(i))
     link.innerHTML+='<i>↗</i><span>'+note+'</span>'
   }
 }else{
   list.forEach(([a,b,text],i)=>{
     const link=btn('#connections',(i+1)+'　'+text,()=>{stop();trace(i)})
     link.setAttribute('aria-current',step===i)
   })
 }
 $('#sourceLink').href='https://github.com/paulhondola/groundly/blob/0a9b3a9/'+file
 $('#sourceLink').textContent=selected>=12?'Read architecture plan ↗':'View '+name+' source ↗'
 $('#play').textContent=timer?'Pause':inspect?'Play search':step===list.length-1?'Replay':'Play trace'
 $('#count').textContent=inspect?near.length+' links':(step+1)+' / '+list.length
 $('#prev').disabled=inspect||step===0
 $('#next').disabled=inspect
}
$('#play').onclick=()=>{
 if(timer){stop();render();return}
 if(inspect){task='Search';step=0}
 if(step===paths[task].length-1)step=0
 if(innerWidth<=850)$('#board').scrollIntoView({block:'start'})
 timer=setInterval(()=>{if(step===paths[task].length-1){stop();render()}else next()},2700)
 trace(step)
}
$('#prev').onclick=()=>{stop();trace(step-1)}
$('#next').onclick=()=>{stop();next()}
$('#expand').setAttribute('aria-label','Expand map')
$('#expand').onclick=()=>{
 $('#expand').setAttribute('aria-label',$('.atlas').classList.contains('expanded')?'Expand map':'Close map')
 const full=$('.atlas').classList.toggle('expanded')
 $('#expand').textContent=full?'Close map ×':'Expand map ↗'
 $('#expand').setAttribute('aria-pressed',full)
}
addEventListener('keydown',e=>{if(e.key==='Escape'&&$('.atlas').classList.contains('expanded'))$('#expand').click()})
function scaleAt(k,px=board.clientWidth/2,py=board.clientHeight/2){
 cancelAnimationFrame(animation)
 const z=Math.max(.19,Math.min(3,k))
 cx+=(px-board.clientWidth/2)*(1/zoom-1/z)
 cy+=(py-board.clientHeight/2)*(1/zoom-1/z)
 zoom=z;paint()
}
$('#plus').onclick=()=>scaleAt(zoom*1.35)
$('#minus').onclick=()=>scaleAt(zoom/1.35)
$('#fit').onclick=()=>fit()
for(const b of document.querySelectorAll('[data-place]'))b.onclick=()=>{
 if(b.dataset.place==='all'){stop();inspect=true;detail=null;render();fit()}
 else choose(Number(b.dataset.place))
}
board.addEventListener('wheel',e=>{
 e.preventDefault()
 const r=board.getBoundingClientRect()
 scaleAt(zoom*Math.exp(-Math.max(-160,Math.min(160,e.deltaY*(e.deltaMode?16:1)))*(e.ctrlKey?.009:.0024)),e.clientX-r.left,e.clientY-r.top)
},{passive:false})
const fingers=new Map()
let moved=false
function gesture(){
 const [a,b]=Array.from(fingers.values())
 return b?[(a[0]+b[0])/2,(a[1]+b[1])/2,Math.max(1,Math.hypot(a[0]-b[0],a[1]-b[1]))]:[a[0],a[1],1]
}
board.onpointerdown=e=>{
 if(e.button!==0)return
 cancelAnimationFrame(animation)
 if(!fingers.size)moved=false
 fingers.set(e.pointerId,[e.clientX,e.clientY])
 e.target.setPointerCapture(e.pointerId)
}
board.onpointermove=e=>{
 if(!fingers.has(e.pointerId))return
 const before=gesture()
 fingers.set(e.pointerId,[e.clientX,e.clientY])
 const [x,y,d]=gesture(),dx=x-before[0],dy=y-before[1]
 if(!moved&&fingers.size===1&&Math.hypot(dx,dy)<3){fingers.set(e.pointerId,before);return}
 moved=true;board.classList.add('drag')
 cx-=dx/zoom;cy-=dy/zoom
 const rect=board.getBoundingClientRect()
 scaleAt(zoom*d/before[2],x-rect.left,y-rect.top)
}
function release(e){fingers.delete(e.pointerId);if(!fingers.size)board.classList.remove('drag')}
board.onpointerup=board.onpointercancel=board.onlostpointercapture=release
board.addEventListener('click',e=>{if(moved&&e.detail){e.preventDefault();e.stopPropagation()}},true)
board.onkeydown=e=>{
 const move={ArrowRight:[1,0],ArrowLeft:[-1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key]
 if(move){cancelAnimationFrame(animation);cx+=move[0]*80/zoom;cy+=move[1]*80/zoom;paint()}
 else if(e.key==='Home')fit()
 else if(e.key==='+'||e.key==='=')scaleAt(zoom*1.35)
 else if(e.key==='-')scaleAt(zoom/1.35)
 else return
 e.preventDefault()
}
board.addEventListener('focusin',e=>{
 if(e.target.matches('button:focus-visible')&&!fingers.size){
  const r=e.target.getBoundingClientRect(),box=board.getBoundingClientRect()
  if(r.top<box.top+42||r.bottom>box.bottom-42||r.left<box.left||r.right>box.right){
    const i=icons.findIndex(b=>b.parentElement.contains(e.target))
    if(i>=0){board.scrollTop=board.scrollLeft=0;fly(...coords[i],zoom)}
  }
 }
})
new ResizeObserver(paint).observe(board)
zoom=Math.max(.2,Math.min(board.clientWidth/876,(board.clientHeight-94)/950))
paint()

render()
