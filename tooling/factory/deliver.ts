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
