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
const coords=nodes.map((_,i)=>[135+i%3*225,[84,246,416,572][Math.floor(i/3)]])
const reduced=matchMedia('(prefers-reduced-motion: reduce)')
let selected=4,task='Search',step=0,timer=null,inspect=true
function stop(){clearInterval(timer);timer=null}
function choose(i){stop();inspect=true;selected=i;render();if(innerWidth<=850)$('#board').scrollIntoView({block:'start',behavior:reduced.matches?'instant':'smooth'})}
function trace(i){step=i;inspect=false;selected=paths[task][step][1];render()}
function next(){trace((step+1)%paths[task].length)}
function btn(parent,title,action){
 const el=document.createElement('button');el.textContent=title;el.onclick=action;$(parent).append(el);return el
}
const controls=['Explore',...Object.keys(paths)].map(name=>btn('#actions',name,()=>{
 stop()
 if(name==='Explore')choose(4)
 else{task=name;trace(0)}
}))
const icons=nodes.map(([name],i)=>{
 const [x,y]=coords[i],b=btn('#nodes','',()=>choose(i))
 b.style.left=x/7.2+'%';b.style.top=y/6.8+'%'
 let dots=''
 for(let j=0;j<100;j++){
   const v=(j+.5)/50-1,r=Math.sqrt(1-v*v),z=Math.cos(j*2.4)*r
   dots+='<circle cx="'+(Math.sin(j*2.4)*r*38)+'" cy="'+(v*38)+'" r="'+(1.95+.85*z)+'" opacity="'+(.6+.38*z)+'"/>'
 }
 b.innerHTML='<svg viewBox="-50 -50 100 100" aria-hidden="true"><circle class="edge" r="48" stroke="#525d6d" fill="#0b0d10"/><g class="dots" fill="#e7eaee">'+dots+'</g></svg><span>'+name+'</span>'
 return b
})
function wires(){
 const [from,to]=paths[task][step]
 let svg=''
 for(const [y,h,label] of [[6,142,'01   CLIENTS & TOOLS'],[162,150,'02   CORE']]){
  svg+='<rect x="14" y="'+y+'" width="692" height="'+h+'" rx="15" fill="#10151c" fill-opacity=".36" stroke="#39404b"/><text x="30" y="'+(y+24)+'" font-size="16" fill="#919baa">'+label+'</text>'
 }
 svg+='<path d="M32 312V474H234V312" stroke="#525d6d" fill="#10151c"/><path d="M254 330H706V663H14V494H254Z" fill="#10151c" fill-opacity=".4" stroke="#555f6a"/><text x="480" y="355" font-size="16" fill="#a6aeba">03   RAG SERVICE</text>'
 for(let [a,b] of edges){
  const lit=inspect?a===selected||b===selected:(from===a&&to===b)||(from===b&&to===a)
  if(!inspect&&b===from&&lit)[a,b]=[b,a]
  const [x,y]=coords[a],[u,v]=coords[b],path='M'+x+' '+(y-14)+' L'+u+' '+(v-14)
  svg+='<path d="'+path+'" stroke="'+(lit?'#b8c2cd':'#3b434f')+'" stroke-width="'+(lit?1.9:1.2)+'" stroke-dasharray="'+([a,b].includes(6)?'5 6':'0')+'"/>'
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
   b.classList.toggle('near',inspect?near.some(([a,c])=>i===a||i===c):i===from)
 })
 wires()
 $('#reading').innerHTML='<small>'+(inspect?kind:task+'　/　'+(step+1)+' of '+list.length)+'</small><h2>'+(inspect?name:label)+'</h2><p>'+(inspect?desc:nodes[from][0]+' → '+nodes[to][0]+'<br>'+messages[task][step])+'</p>'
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
 $('#sourceLink').textContent='View '+name+' source ↗'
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
render()
