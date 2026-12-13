import {useDiskBlocked} from './repository';
import React, {useState} from 'react';
export type PRStatus = {state?:string;head?:string;base?:string;external_head?:boolean;merged_at?:string;merge_commit_sha?:string;checked_at?:string;error?:string};
export function PRLifecycle({run,onSelect}:{run:{id:string;pr_lifecycle?:PRStatus;recovery_run_id?:string};onSelect:(id:string)=>void}) {
 const diskBlocked=useDiskBlocked();
  const [status,setStatus]=useState<PRStatus|undefined>(run.pr_lifecycle);
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[confirm,setConfirm]=useState(false);
  const current=status && (!run.pr_lifecycle?.checked_at || (status.checked_at||'')>run.pr_lifecycle.checked_at)?status:run.pr_lifecycle;
  async function request(action:string,body:object={}) {
    const response=await fetch(`/v1/runs/${run.id}/pr/${action}`,{method:'POST',headers:{'Content-Type':'application/json','x-sdlc-client':'local-demo'},body:JSON.stringify(body)});
    const result=await response.json();
    if(!response.ok) throw new Error(typeof result.detail==='string'?result.detail:'PR operation failed. Refresh and retry.');
    return result;
  }
  async function refresh(){setBusy(true);setError('');setConfirm(false);try{setStatus(await request('refresh'));}catch(e){setError(String(e));}finally{setBusy(false);}}
  async function recover(){setBusy(true);setError('');try{const result=await request('recover',{expected_head:current?.head,expected_base:current?.base,confirmed:true});onSelect(result.id);}catch(e){setError(String(e));}finally{setBusy(false);setConfirm(false);}}
  return <section className={"approval " + (current?.state === "pr_merged" ? "pr-success" : current?.state === "pr_conflicted" ? "pr-failure" : "")} aria-label="PR lifecycle">
    <h3>GitHub PR status</h3>
    <p>{current?.error || current?.state?.replaceAll('_',' ') || 'Status not checked yet.'}</p>
    {current?.checked_at&&<small>Last checked: {new Date(current.checked_at).toLocaleString()}</small>}
    {current?.merge_commit_sha&&<p>Merged commit: <code>{current.merge_commit_sha}</code>{current.merged_at&&` at ${current.merged_at}`}</p>}
    <p>Merge stays manual in GitHub. Status refresh does not spend model tokens.</p>
    <button disabled={busy} onClick={refresh}>Refresh PR Status</button>
    {current?.external_head&&<p role="alert">The PR head differs from this run’s verified candidate. Recovery is blocked to protect external commits.</p>}
    {run.recovery_run_id?<button onClick={()=>onSelect(run.recovery_run_id!)}>View recovery run</button>:!current?.error&&!current?.external_head&&['pr_behind_base','pr_conflicted'].includes(current?.state||'')&&<button disabled={busy} onClick={()=>setConfirm(true)}>Update Against Latest main &amp; Reverify</button>}
    {confirm&&<div role="dialog" aria-label="Confirm branch recovery"><p>This starts paid planning after baseline checks. You must approve the new plan before implementation. All tests and independent reviews run again; the existing PR is updated only if its head is unchanged. No automatic merge.</p><button disabled={diskBlocked||busy} onClick={recover}>Confirm recovery and planning</button><button disabled={busy} onClick={()=>setConfirm(false)}>Cancel</button></div>}
    {error&&<p role="alert">{error}</p>}
  </section>;
}
