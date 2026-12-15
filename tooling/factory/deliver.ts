import {execFileSync} from "node:child_process"
import {readFileSync, realpathSync} from "node:fs"
import {isAbsolute,resolve} from "node:path"

const repo = "paulhondola/groundly"
const origins = ["https://github.com/"+repo, "git@github.com:"+repo]
const sha = /^[a-f0-9]{40}$/
const ensure = (ok, reason) => { if (!ok) throw Error(reason) }
function command(cwd, bin, args, input = "") {
  try {
    return execFileSync(bin, args, {cwd,input,encoding:"utf8",timeout:60000,
      env:{...process.env,GH_PROMPT_DISABLED:"1",GIT_TERMINAL_PROMPT:"0"},
      maxBuffer:4*1024*1024,stdio:"pipe"}).trimEnd()
  } catch {
    throw Error(bin+" "+args[0]+" failed or timed out. Inspect locally before retrying.")
  }
}
function git(root,...args) {return command(root,"git",args)}
const head = root=>git(root,"rev-parse","HEAD")
const branch = root=>git(root,"symbolic-ref","--short","HEAD")
function clean(root){
  ensure(git(root,"status","--porcelain","--untracked-files=normal")==="", "Working tree is dirty")
  for(const flag of [[],["--push"]]){
    const url=git(root,"remote","get-url",...flag,"--all","origin")
    ensure(origins.includes(url.replace(/\.git$/,"")), "Unexpected Groundly remote")
  }
}
function validate(item){
  ensure(sha.test(item.base) && item.branch!=="main" && /^[a-zA-Z0-9][\w./-]*$/.test(item.branch),
         "Invalid branch or main baseline")
  ensure(/^[\w][\w./-]*\.md$/.test(item.plan) && !item.plan.split("/").includes(".."),"Invalid plan path")
}
function boxes(text){
  let fence="", marks=[]
  const body=text.split("\n").map(line=>{
    const f=line.match(/^\s*(`{3,}|~{3,})/)
    if(f){
      if(!fence)fence=f[1]
      else if(f[1].startsWith(fence)&&line.trim()===f[1])fence=""
      return line
    }
    return fence?line:line.replace(/^(\s*[-*+] \[)([ xX])(\]\s)/,(_,a,m,b)=>{
      marks.push(m!==" ")
      return a+" "+b
    })
  }).join("\n")
  return {body,marks}
}
export function preflight(root,item){
  validate(item)
  ensure(isAbsolute(root)&&realpathSync(root)===root&&git(root,"rev-parse","--show-toplevel")===root,"Use the canonical project root")
  clean(root)
  ensure(branch(root)===item.branch,"Wrong branch")
  git(root,"merge-base","--is-ancestor",item.base,"HEAD")
  const path=resolve(root,item.plan)
  ensure(realpathSync(path)===path,"Plan must not be a symlink")
  const text=readFileSync(path,"utf8")
  ensure(text.trimEnd()===git(root,"show","HEAD:"+item.plan),"Plan differs from HEAD")
  ensure(boxes(text).marks.includes(false),"No remaining tasks")
  return {...item,root,start:head(root),text}
}

const choices = ["sonnet-advisor","sonnet","opus"]
export function route(name,input){
  ensure(choices.includes(name),"Unknown Claude route")
  const instanceId=name==="sonnet-advisor"?input.advisorInstance:"claudeAgent"
  ensure(instanceId && (name!=="sonnet-advisor" ||
    (input.advisorVerified===true && instanceId!=="claudeAgent")),"Verify isolated Opus Advisor first")
  return {instanceId,model:name==="opus"?"claude-opus-5-5":"claude-sonnet-5-5"}
}
export const opus = text=>/^Advisor: (?:Claude )?Opus(?: [\d.]+)?$/i.test(String(text).trim().split("\n")[0])
export function delay(at,now,previous){
  const time=Date.parse(at)
  return /(?:Z|[+-]\d\d:\d\d)$/.test(at)&&time>now&&time>previous?time-now:0
}

// Scope every durable name to the queue item and attempt. Never store raw CLI logs.
function* step(key,fn){
  const r=yield* T3.step.try(key,{returns:Schema.Unknown,retry:{times:0}},
    Effect.try({try:fn,catch:e=>new Error(e.message)}))
  if(r.outcome!=="done")return yield* T3.stop(key+" failed. Inspect the checkout and run history. "+r.reason)
  return r.value
}
function* question(key,title,options){
  const answer=yield* T3.ask(key,{title,choices:options})
  if(Option.isNone(answer)||answer.value.choice==="stop")return yield* T3.stop("Stopped at "+key)
  return answer.value
}
function failure(thread,reason){
  let at=null,quota=/weekly limit|usage limit|rate limit|out of usage credits/i.test(reason)
  if(thread?.threadId){
    try{
      const data=JSON.parse(command(process.cwd(),"t3",["thread","show",thread.threadId,"--json","--messages","2"]))
      const last=data.messages?.at(-1)
      const msg=last?.role==="assistant"?last.text:""
      quota ||= /usage limit|weekly limit|rate limit|out of usage credits/i.test(data.error||"") ||
        /^you.ve hit your (weekly|usage|session) limit/i.test(msg)
      if(data.thread.activeRunId || data.thread.pendingRequestCount)return {unsafe:true}
      if(quota && data.thread.status==="failed")at=data.thread.usageLimitResetAt??null
    }catch{return {unsafe:true}}
  }
  return {quota,at,now:Date.now()}
}
function* runStage(key,input,initial,brief,returns,existing=null){
  let selected=initial,answer="",lastReset=0
  for(let n=0;;n++){
    const id=key+"-"+n
    const model=route(selected,input)
    const start={project:input.project,model,runtimeMode:"auto"}
    let thread=existing, result
    if(selected==="sonnet-advisor"){
      const check=yield* T3.agent.try(id+"-advisor",{...(thread?{thread}:start),brief:"/advisor",timeout:"90 seconds"})
      if(check.outcome!=="done")result=check
      else if(!opus(check.value))return yield* T3.stop("Opus Advisor unverified. Check the isolated profile.")
      else thread=check.thread
    }
    if(!result)result=yield* T3.agent.try(id+"-work",{
      ...(thread?{thread}:start),timeout:key.includes("implement")?"90 minutes":"45 minutes",
      quiet:"15 minutes",brief:brief+answer,returns
    })
    if(result.outcome==="done" && result.value.status!=="blocked")return result
    const reason=result.reason||result.value?.question||"Blocked"
    const state=yield* step(id+"-failure",()=>failure(result.thread,reason))
    if(state.unsafe || /still be at work|could not be stopped/i.test(reason))
      return yield* T3.stop("Check for a running or interrupted turn before resuming.")
    const ms=delay(state.at,state.now,lastReset)
    if(state.quota && ms && input.workflowOwnsResume===true){
      lastReset=state.now+ms
      yield* T3.sleep(id+"-reset",ms+" millis")
      yield* step(id+"-check",()=>{
        ensure(Date.now()>=lastReset,"Reset time not reached")
        const s=failure(result.thread,reason)
        ensure(!s.unsafe,"Original thread still active")
        return true
      })
    }else{
      const action=yield* question(id+"-decision",state.quota?"Claude usage limit. Resume only after reset.":String(reason).slice(0,250),
        ["retry",...choices.filter(x=>x!==selected&&(x!=="sonnet-advisor"||input.advisorVerified)),
         {value:"answer",requireReason:true},"stop"])
      if(choices.includes(action.choice))selected=action.choice
      if(action.choice==="answer")answer+="\nPaul replied: "+action.reason
    }
    existing=null
    answer+="\nInspect interrupted work and existing commits first. Never reset, stash or repeat verified work."
  }
}

function verifyCheckout(b,expected){
  clean(b.root)
  ensure(branch(b.root)===b.branch && head(b.root)===expected,"Branch or head changed")
}
function verifyCommits(b,from,commits){
  const current=head(b.root)
  verifyCheckout(b,current)
  git(b.root,"merge-base","--is-ancestor",from,current)
  const ids=git(b.root,"rev-list","--reverse",from+".."+current).split("\n")
  ensure(current!==from && JSON.stringify(ids)===JSON.stringify(commits),"Unreported or missing commits")
  ensure(!git(b.root,"rev-list","--merges",from+".."+current),"Unexpected merge")
  return current
}
export function verifyWork(b,result){
  ensure(result.status==="done","Gate blocked")
  const current=verifyCommits(b,b.start,result.commits)
  let previous=boxes(b.text)
  for(const id of result.commits){
    const next=boxes(git(b.root,"show",id+":"+b.plan)+"\n")
    ensure(previous.body.trimEnd()===next.body.trimEnd(),"Plan changed")
    ensure(previous.marks.every((v,i)=>!v||next.marks[i]),"Progress reverted")
    ensure(next.marks.some((v,i)=>v&&!previous.marks[i]),"Commit without task ticks")
    const files=git(b.root,"diff-tree","--no-commit-id","-r","--name-only",id)
    ensure(files.split("\n").some(path=>path!==b.plan),"Checkbox-only commit")
    previous=next
  }
  ensure(previous.marks.every(Boolean),"Plan unfinished")
  return {head:current,summary:result.summary}
}
const workSchema=Schema.Struct({status:Schema.Literals(["done","blocked"]),summary:Schema.String,
  question:Schema.String,commits:Schema.Array(Schema.String)})
const rules="Read AGENTS.md and the three binding rules. Use CodeGraph first if indexed. "+
  "One task at a time. Never publish, push, merge, switch branches, stash, reset or change settings. "+
  "Run required repository checks. Stop on failed gates. Return done or blocked, question (empty if none), "+
  "a short public-safe summary without personal data, credentials, raw logs or course content, "+
  "and every full commit SHA in chronological order since the specified baseline, including resumed work."
function* implement(id,input,b){
  const brief=rules+"\nBaseline "+b.start+". Read git log and "+b.plan+
    ". Use Superpowers executing-plans inline, TDD and Ponytail simplicity. Use Impeccable for web work. "+
    "Skip task reviews. Only remaining tasks, in order. Commit each with its checked boxes and actual work. "+
    "Never change any other plan text. Recheck intermediate acceptance gates."
  const result=yield* runStage(id+"-implement",input,input.implement??"sonnet-advisor",brief,workSchema)
  return yield* step(id+"-verify",()=>verifyWork(b,result.value))
}
