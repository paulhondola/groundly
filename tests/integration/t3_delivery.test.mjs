import test from 'node:test'
import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import {realpathSync, mkdtempSync, writeFileSync, rmSync, symlinkSync, readFileSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'

const schema = () => ({})
globalThis.Schema = new Proxy({}, {get:()=>schema})
globalThis.Effect = {fn: fn=>fn, try: x=>x}
globalThis.T3 = {workflow: (name,options,run)=>({name,options,run})}
const d = await import('../../tooling/factory/deliver.ts')
function repo(t){
 const root=mkdtempSync(join(realpathSync(tmpdir()),'groundly-'))
 t.after(()=>rmSync(root,{recursive:true,force:true}))
 const git=(...args)=>execFileSync('git',args,{cwd:root,encoding:'utf8'}).trim()
 const put=(path,text)=>writeFileSync(join(root,path),text)
 git('init','-q','-b','main')
 git('config','user.name','Test')
 git('config','user.email','test@example.org')
 git('config','commit.gpgsign','false')
 git('config','core.hooksPath','/dev/null')
 git('remote','add','origin','https://github.com/paulhondola/groundly.git')
 put('README','start')
 git('add','.');git('commit','-qm','base')
 const base=git('rev-parse','HEAD')
 git('update-ref','refs/remotes/origin/main',base)
 git('switch','-qc','feature')
 const plan='- [ ] first\n- [ ] second\n'
 put('plan.md',plan);git('add','.');git('commit','-qm','plan')
 return {root,put,git,plan,item:{branch:'feature',plan:'plan.md',base}}
}
test('preflight: clean and pinned, no main, dirty or escaped plans',t=>{
 const {root,put,git,item}=repo(t)
 const check=(patch={})=>d.preflight(root,{...item,...patch})
 assert.equal(check().start,git('rev-parse','HEAD'))
 for(const patch of [{branch:'main'},{branch:'other'},{plan:'../plan.md'},{plan:'README'},{base:'main'}])assert.throws(()=>check(patch))
 put('junk','x');assert.throws(()=>check());git('add','junk');assert.throws(()=>check())
 symlinkSync('../x',join(root,'link.md'));git('add','.');git('commit','-qm','links')
 assert.throws(()=>check({plan:'link.md'}))
 put('plan.md','- [x] all');assert.throws(()=>check())
 git('commit','-qam','done');assert.throws(()=>check())
})
test('route: isolated advisor and explicit Claude choices only',()=>{
 assert.throws(()=>d.route('sonnet-advisor',{}))
 assert.throws(()=>d.route('sonnet-advisor',{advisorInstance:'claudeAgent',advisorVerified:true}))
 assert.throws(()=>d.route('codex',{}))
 assert.equal(d.route('sonnet',{}).model,'claude-sonnet-5-5')
 assert.equal(d.route('sonnet-advisor',{advisorInstance:'isolated',advisorVerified:true}).instanceId,'isolated')
 assert.ok(d.opus('Advisor: Opus 5.5\nUsage: ...'))
 assert.ok(!d.opus('Advisor: off\nUsage: /advisor opus'))
})
test('route: only confirmed future reset, no duplicate wakeup',()=>{
 const now=Date.parse('2026-12-15T00:00:00Z')
 const when='2026-12-16T00:00:00Z'
 assert.equal(d.delay(when,now,0),86400000)
 for(const x of [undefined, 'tomorrow',when])assert.equal(d.delay(x,now,now+86400000),0)
 assert.equal(d.delay(when,now+86400001,0),0)
})
function task(r,plan,work=true){
 r.put('plan.md',plan)
 if(work)r.put('README',plan)
 r.git('commit','-qam','task')
 return r.git('rev-parse','HEAD')
}
test('work: resume after first commit and reject foreign changes',t=>{
 const r=repo(t), b=d.preflight(r.root,r.item)
 const commits=[task(r,r.plan.replace('[ ]','[x]'))]
 const work={status:'done',summary:'ok',commits}
 assert.throws(()=>d.verifyWork(b,work),/unfinished/)
 commits.push(task(r,r.plan.replaceAll('[ ]','[x]')))
 assert.equal(d.verifyWork(b,work).head,commits[1])
 assert.throws(()=>d.verifyWork(b,{...work,commits:commits.slice(1)}))
 assert.throws(()=>d.verifyWork(b,{...work,status:'blocked'}))
})
test('work: reject edited requirements, fake completion or reverted ticks',t=>{
 for(const change of ['different','removed','empty','reverted']){
  const r=repo(t),b=d.preflight(r.root,r.item)
  const commits=[task(r,r.plan.replace('[ ]','[x]'))]
  let text=r.plan.replaceAll('[ ]','[x]')
  if(change==='different')text+='new rule'
  if(change==='removed')text=text.split('\n')[0]
  if(change==='reverted')text=r.plan
  commits.push(task(r,text,change!=='empty'))
  assert.throws(()=>d.verifyWork(b,{commits,status:'done',summary:'ok'}))
 }
})
test('delivery: reconcile interrupted pushes and creates without duplicates',()=>{
 const sha='a'.repeat(40)
 const b={branch:'feature'}
 let remote=null,prs=[],writes=[]
 const port={remote:()=>remote,list:()=>prs,push:()=>{writes.push('push');remote=sha;throw Error('interrupted')},
 create:()=>{writes.push('create');prs=[{number:8,headRefOid:sha,isDraft:true,baseRefName:'main',headRefName:'feature',isCrossRepository:false}];throw Error('interrupted')}}
 assert.throws(()=>d.publish(b,{head:sha},port))
 assert.throws(()=>d.publish(b,{head:sha},port))
 assert.equal(d.publish(b,{head:sha},port),8)
 prs.push(prs[0]);assert.throws(()=>d.publish(b,{head:sha},port))
 port.list=()=>{throw Error('offline')};assert.throws(()=>d.publish(b,{head:sha},port))
 assert.deepEqual(writes,['push','create'])
})
test('delivery: missing, stale and incomplete CI cannot turn green',()=>{
 const jobs=['cli','mcp','server','client','contracts','telemetry','rag'].map(x=>'py ('+x+')').concat('workspace','web','macos')
 const checks=jobs.map(name=>({name,status:'completed',conclusion:'success',head_sha:'current',app:{slug:'github-actions'}}))
 assert.equal(d.ci([], 'current'),'missing')
 assert.equal(d.ci(checks,'old'),'missing')
 assert.equal(d.ci(checks.slice(1),'current'),'missing')
 assert.equal(d.ci(checks,'current'),'passing')
 checks[0].status='queued';assert.equal(d.ci(checks,'current'),'pending')
 checks[0].status='completed';checks[0].conclusion='failure';assert.equal(d.ci(checks,'current'),'failed')
})
test('delivery: timeout and two-round budget then explicit extension',()=>{
 assert.equal(d.expired('missing',300000),true)
 assert.equal(d.expired('pending',3599999),false)
 assert.equal(d.expired('pending',3600000),true)
 assert.equal(d.budget(1,0),true)
 assert.equal(d.budget(2,0),false)
 assert.equal(d.budget(2,1),true)
 assert.equal(d.budget(3,1),false)
})
function reviewed(){
 const scope={head:'a',target:'main',mergeBase:'b'}
 const roles=['correctness','architecture','security','simplicity','testing','reliability','performance','grounding','usability','requirements']
 const report={...scope,verdict:'Ready',findings:[],coverage:roles.map(role=>({role:role+'-reviewer',status:'reviewed',head:'a',evidence:'verified'}))}
 return {scope,report}
}
test('review: only ten distinct completed roles with fresh evidence can pass',()=>{
 const {scope,report}=reviewed()
 assert.ok(d.canReady(scope,report))
 for(const patch of [{target:'other'},{mergeBase:'c'},{head:'b'}])assert.ok(!d.canReady({...scope,...patch},report))
 for(const patch of [{coverage:report.coverage.slice(1)},{verdict:'Incomplete'},{verdict:'Block'},
  {findings:[{severity:'blocker'}]}])assert.ok(!d.canReady(scope,{...report,...patch}))
 for(const patch of [{status:'failed'},{role:'testing-reviewer'},{head:'b'},{evidence:''}]){
  const copy=structuredClone(report);Object.assign(copy.coverage[0],patch)
  assert.ok(!d.canReady(scope,copy))
 }
})
