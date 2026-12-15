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
