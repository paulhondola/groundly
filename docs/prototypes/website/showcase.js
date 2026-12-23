(()=>{
const passages=['Dynamic scheduling','Static scheduling','Thread assignment']
const channels=[[1,0,2],[0,2,1],[2,0,1]]
const actions=['Library','Index','Search','Idle']
const notes=['Core reads your saved subjects. Opening the library alone doesn’t start the RAG worker.','Core starts RAG on demand. It extracts the lecture, builds embeddings and indexes the text.','Core asks RAG for relevant passages. RAG combines search results and returns their source locations.','After its idle timeout, the worker can exit and release model memory. Core stays available.']
document.querySelectorAll('.demo').forEach(box=>{
const research=box.dataset.kind==='research',full=document.body.classList.contains('lab')
const labels=research?(full?['BM25','Dense','Sparse','Combined']:['Keyword','Combined']):actions
box.innerHTML='<small>'+(research?'Example rankings · OpenMP':'Service activity · Simulation')+'</small>'+(research?'<strong>Who gets the next chunk of work?</strong>':'')+'<div class="switches"></div><div class="output" aria-live="polite"></div>'
const controls=box.querySelector('.switches'),out=box.querySelector('.output')
function select(i){
Array.from(controls.children).forEach((el,j)=>el.setAttribute('aria-pressed',j===i))
if(research){
const combined=i===labels.length-1
const data=passages.map((title,id)=>{
const ranks=channels.map(row=>row.indexOf(id)+1)
return {title,ranks,score:ranks.reduce((a,r)=>a+1/(60+r),0)}
}).sort((a,b)=>combined?b.score-a.score:a.ranks[i]-b.ranks[i])
out.innerHTML=data.map(({title,ranks,score},j)=>'<div class="rank"><code>0'+(j+1)+'</code><b>'+title+'</b><code>'+(combined?score.toFixed(5):'#'+ranks[i])+'</code><i style="width:'+(100-j*26)+'%"></i></div>').join('')+'<p>'+(combined?'Dynamic scheduling leads because it ranks near the top in all three searches.':[
'Keyword matches put static scheduling first. Try combining the rankings.',
'The dense model compares meaning. Here it puts dynamic scheduling first.',
'Sparse retrieval compares weighted terms. Here it favors thread assignment.'][i])+'</p>'
if(full)document.querySelector('#calc').textContent=combined?'Dynamic scheduling → 1/62 + 1/61 + 1/62 = '+data[0].score.toFixed(5):labels[i]+' → '+data.map(x=>x.title).join(' → ')
}else{
const hot=i===1||i===2
const nodes=[[80,122,'Study page',true],[235,122,'Core',true],[390,122,'RAG',hot]]
let svg='<svg viewBox="0 0 470 240" role="img" aria-label="'+actions[i]+' service flow"><path d="M80 122H235" stroke="#bec6d1"/><path d="M235 122H390" stroke="'+(hot?'#bec6d1':'#39404b')+'" stroke-dasharray="'+(hot?'0':'4 6')+'"/>'
for(const [x,y,label,on] of nodes){
svg+='<circle cx="'+x+'" cy="'+y+'" r="51" fill="#101318" stroke="#303741"/>'
for(let k=0;k<95;k++){
const v=(k+.5)/95*2-1,a=k*2.39996,u=Math.sqrt(1-v*v),z=Math.cos(a)*u
svg+='<circle cx="'+(x+Math.sin(a)*u*40)+'" cy="'+(y+v*40)+'" r="'+(1.45+z*.55)+'" opacity="'+(on?.61+.38*z:.16)+'" fill="#e7eaee"/>'
}
svg+='<text x="'+x+'" y="48" text-anchor="middle" fill="#e7eaee">'+label+'</text><text x="'+x+'" y="204" text-anchor="middle" fill="#9ea7b6">'+(x===390?['Off','Indexing','Retrieving','Unloaded'][i]:x===235?'Running':'Open')+'</text>'
}
out.innerHTML=svg+'</svg><p>'+notes[i]+'</p>'
if(full)document.querySelector('#trace').textContent=['Study page → Core → subject catalog','Study page → Core → RAG → extraction → index','Study page → Core → RAG → ranked passages → Core','Idle timeout → worker exits → Core stays online'][i]
}}
labels.forEach((s,i)=>{const b=document.createElement('button');b.textContent=s;b.onclick=()=>select(i);controls.append(b)})
select(research?0:2)
})
})()
