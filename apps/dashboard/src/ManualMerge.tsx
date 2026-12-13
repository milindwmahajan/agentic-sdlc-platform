import React, {useState} from 'react';

type StoppedRun = {
  id: string;
  revision: number;
  repository?: string;
  candidate?: string | null;
  backlog_item_id?: string;
  approved_revision?: number;
};

export function ManualMerge({run,disabled,onLinked}:{
  run:StoppedRun;
  disabled:boolean;
  onLinked:()=>void;
}) {
  const [number,setNumber]=useState('');
  const [head,setHead]=useState(run.candidate || '');
  const [confirmed,setConfirmed]=useState(false);
  const [linked,setLinked]=useState(false);
  const [pending,setPending]=useState(false);
  const [error,setError]=useState('');
  const valid=/^[1-9]\d{0,9}$/.test(number) && /^[a-f0-9]{40}$/.test(head);
  async function link(){
    if(!valid || pending || disabled || !confirmed) return;
    setPending(true);
    setError('');
    try {
      const response=await fetch(`/v1/runs/${encodeURIComponent(run.id)}/pr/reconcile`,{
        method:'POST',
        headers:{'Content-Type':'application/json','X-SDLC-Client':'local-demo','x-sdlc-repository':run.repository!},
        body:JSON.stringify({number:Number(number),expected_head:head,expected_revision:run.revision,confirmed:true}),
      });
      if(!response.ok){
        const result=await response.json();
        throw Error(typeof result.detail==='string'?result.detail:'Unable to verify merge. Check the PR and refresh.');
      }
      setLinked(true);
      onLinked();
    } catch(e){setError((e as Error).message);}
    finally {setPending(false);}
  }
  if(linked) return <p role="status">Merge verified. Refreshing delivery status…</p>;
  return <details className="approval">
    <summary>Already merged on GitHub? Link the PR</summary>
    <p>The PR description must reference BL-{run.backlog_item_id!.slice(0,8)}. Studio verifies the merge on GitHub and keeps the stopped run history. No model calls.</p>
    <label>PR number<input value={number} inputMode="numeric" onChange={e=>{setNumber(e.target.value.trim());setConfirmed(false);}}/></label>
    <label>PR head commit SHA (40 characters)<input value={head} readOnly={!!run.candidate} onChange={e=>{setHead(e.target.value.trim().toLowerCase());setConfirmed(false);}}/></label>
    <label><input type="checkbox" checked={confirmed} disabled={!valid} onChange={e=>setConfirmed(e.target.checked)}/>I verified this PR delivers ticket revision {run.approved_revision} in {run.repository}.</label>
    {error && <p role="alert">{error}</p>}
    <button type="button" disabled={disabled || !valid || !confirmed || pending} onClick={()=>void link()}>{pending?'Verifying merge…':'Verify and link merged PR'}</button>
  </details>;
}
