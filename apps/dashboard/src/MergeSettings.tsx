import {Select} from "./Select";
import React, {useEffect, useState} from 'react';

type Policy = {mode:'manual'|'automatic';revision:number};
type Props = {request:(path:string,body?:unknown)=>Promise<any>};
export function MergeSettings({request}:Props) {
  const [policy,setPolicy]=useState<Policy|null>(null);
  const [mode,setMode]=useState<'manual'|'automatic'>('manual');
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState('');
  const [confirmed,setConfirmed]=useState(false);
  async function load() {
    setBusy(true);setMessage('');
    try {const p=await request('/merge-policy');if(!['manual','automatic'].includes(p.mode)) throw Error('Merge policy unavailable');setPolicy(p);setMode(p.mode);setConfirmed(false);}
    catch(e){setMessage((e as Error).message);setPolicy(null);} finally{setBusy(false);}
  }
  useEffect(()=>{void load();},[]);
  async function check() {
    setBusy(true);setMessage('');
    try{const result=await request('/merge-policy/check',{});setMessage(result.reason);}
    catch(e){setMessage((e as Error).message);}finally{setBusy(false);}
  }
  async function save() {
    if(!policy)return;
    setBusy(true);setMessage('');
    try{const p=await request('/merge-policy',{mode,expected_revision:policy.revision});setPolicy(p);setConfirmed(false);setMessage(mode==='manual'?'Manual merge saved. Pending automatic merges will stop when they next check policy. A merge already submitted to GitHub cannot be recalled.':'Automatic merge enabled for future runs using the repository default. Runs with an older policy revision will stop before merging.');}
    catch(e){setMessage((e as Error).message);}finally{setBusy(false);}
  }
  return <section className="panel" aria-label="Merge configuration">
    <h2>Repository merge policy</h2>
    <p>Choose who makes the final merge decision. Independent code and security reviews are required in both modes.</p>
    <label>Default merge behavior<Select aria-label="Default merge behavior" value={mode} disabled={busy||!policy} onChange={e=>{setMode(e.target.value as Policy['mode']);setConfirmed(false);}}>
      <option value="manual">Manual — review and merge in GitHub</option>
      <option value="automatic">Automatic — merge only after every gate passes</option>
    </Select></label>
    <p>Automatic mode requires trusted GitHub checks, current code and policy, and strict branch protection enforced for administrators. Repository rules requiring human approval still apply. Failed or missing checks stop merging.</p>
    {mode==='automatic'&&<label><input type="checkbox" checked={confirmed} disabled={busy} onChange={e=>setConfirmed(e.target.checked)}/>I authorize the platform to merge future approved runs using this repository policy.</label>}
    {message&&<p className="notice status-banner" role="status">{message}</p>}
    <div className="actions"><button onClick={()=>void check()} disabled={busy}>Check prerequisites</button><button onClick={()=>void save()} disabled={busy||!policy||(mode==='automatic'&&!confirmed)}>Save merge policy</button><button onClick={()=>void load()} disabled={busy}>Reload merge policy</button></div>
    <p className="helper">This installation has a local owner access boundary. Multi-user administrative permissions are not implemented. Merging does not confirm deployment success.</p>
  </section>;
}
