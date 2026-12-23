const $=s=>document.querySelector(s)
const names=['Dynamic scheduling','Static scheduling','Thread assignment']
const inputs=[[1,0,2],[0,2,1],[2,0,1]]
const channels=['BM25','Dense','Sparse']
let active=[true,true,true],result,trial=0
const buttons=channels.map((name,i)=>{
  const button=document.createElement('button')
  button.textContent=name
  button.onclick=()=>{active[i]=!active[i];render()}
  $('#channels').append(button)
  return button
})
function render(){
  const selected=inputs.filter((_,i)=>active[i])
  buttons.forEach((b,i)=>{
    b.setAttribute('aria-pressed',active[i])
    b.disabled=active[i]&&selected.length===1
  })
  result=names.map((name,id)=>{
    const ranks=selected.map(list=>list.indexOf(id)+1)
    return {name,id,ranks,score:ranks.reduce((sum,r)=>sum+1/(60+r),0)}
  }).sort((a,b)=>b.score-a.score||a.id-b.id)
  const first=result[0]
  $('#trial').textContent='First place　 /　 Passage 0'+(first.id+1)
  $('#winner').textContent=first.name
  $('#observe').textContent=selected.length===1?'Only '+channels[active.indexOf(true)]+' is contributing. Add another channel to compare.':
    first.score===result[1].score?'The top scores tie. Both passages have the same number of votes, so the smaller passage ID wins.':
    'This passage ranks '+first.ranks.map(n=>'#'+n).join(' and ')+' across the selected channels. Its total is the highest.'
  $('#calc').textContent=first.ranks.map(n=>'1/'+(60+n)).join(' + ')+' = '+first.score.toFixed(5)
  let svg=''
  const cols=channels.map((name,i)=>active[i]?name:null).filter(Boolean).concat('Final')
  const x=i=>84+450*i/(cols.length-1),y=i=>84+82*i
  cols.forEach((label,i)=>{
    svg+='<text x="'+x(i)+'" y="34" text-anchor="middle" fill="#c1c8d1" font-size="19">'+label+'</text>'
  })
  result.forEach(({ranks,id},order)=>{
    const levels=ranks.map(n=>n-1).concat(order)
    const alpha=[1,.64,.42][order]
    svg+='<g opacity="'+alpha+'" fill="#e7eaee">'
    for(let i=1;i<levels.length;i++){
      const len=Math.ceil((x(i)-x(i-1))/6)
      for(let j=1;j<len;j++){
        const f=j/len,k=f*f*(3-2*f)
        svg+='<circle cx="'+(x(i-1)+(x(i)-x(i-1))*f)+'" cy="'+(y(levels[i-1])*(1-k)+y(levels[i])*k)+'" r="'+(order?1.4:2.1)+'"/>'
      }
    }
    levels.forEach((rank,i)=>{
      svg+='<circle cx="'+x(i)+'" cy="'+y(rank)+'" r="20" stroke="#e7eaee" fill="#111418"/><text text-anchor="middle" x="'+x(i)+'" y="'+(y(rank)+6)+'" font-size="17">0'+(id+1)+'</text>'
    })
    svg+='</g>'
  })
  names.forEach((name,i)=>{svg+='<text x="'+(24+200*i)+'" y="309" font-size="17" fill="#adb5c2">0'+(i+1)+'</text><text x="'+(24+200*i)+'" y="340" font-size="19" font-family="G,Arial" fill="#e7eaee">'+name+'</text>'})
  $('#chart').innerHTML=svg
  $('#chart').setAttribute('aria-label',result.map((r,i)=>(i+1)+'. '+r.name+' '+r.score.toFixed(5)).join(', '))
}
$('#record').onclick=()=>{
  const flags=active.slice(),row=$('#journal').insertRow(0)
  for(const s of [++trial,channels.filter((_,i)=>flags[i]).join(' + '),result[0].name,result[0].score.toFixed(5)])row.insertCell().textContent=s
  const b=document.createElement('button')
  b.textContent='Load'
  b.onclick=()=>{active=flags.slice();render();$('#channels').scrollIntoView({block:'center'})}
  row.insertCell().append(b)
  $('#empty').textContent=trial+' recorded · Stored until you reload this page.'
  $('#record').textContent='Record trial ('+trial+')'
}
$('#reset').onclick=()=>{active=[true,true,true];render()}
render()
