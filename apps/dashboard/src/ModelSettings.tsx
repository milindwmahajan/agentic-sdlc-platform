import {Select} from "./Select";
import React from 'react';
export type ModelOption = {id:string; provider:string; model:string; reasoning_effort?:string; available:boolean};
export type ModelCatalog = {options:ModelOption[]; defaults:Record<string,string>; roles:string[]};
export const roleNames:Record<string,string> = {planner:'Analysis & planning',implementer:'Development & repair',test_author:'Independent tests',code_review:'Code review',security_review:'Security review'};
export function validSelection(catalog:ModelCatalog|null,selection:Record<string,string>) {
  return !!catalog && catalog.roles.every(role => catalog.options.some(o=>o.id===selection[role]&&o.available));
}
export function ModelSettings({catalog,selection,onChange,disabled=false}:{catalog:ModelCatalog;selection:Record<string,string>;onChange:(value:Record<string,string>)=>void;disabled?:boolean}) {
  return <div className="model-settings">{catalog.roles.map(role=>{
    const current=catalog.options.find(o=>o.id===selection[role]);
    const provider=current?.provider ?? '';
    const providers=[...new Set(catalog.options.map(o=>o.provider))];
    return <fieldset key={role} disabled={disabled}><legend>{roleNames[role] ?? role}</legend><div className="model-fields">
      <label>Provider for {roleNames[role] ?? role}<Select aria-label={`Provider for ${roleNames[role] ?? role}`} value={provider} onChange={e=>{const next=catalog.options.find(o=>o.provider===e.target.value&&o.available);onChange({...selection,[role]:next?.id??''});}}>
        {!provider&&<option value="">Choose provider</option>}{providers.map(p=><option key={p} value={p} disabled={!catalog.options.some(o=>o.provider===p&&o.available)}>{p === 'openai'?'OpenAI':p==='anthropic'?'Anthropic':p}</option>)}
      </Select></label>
      <label>Model for {roleNames[role] ?? role}<Select aria-label={`Model for ${roleNames[role] ?? role}`} value={current?.id??''} onChange={e=>onChange({...selection,[role]:e.target.value})}>
        {!current&&<option value="">Choose an approved model</option>}{catalog.options.filter(o=>o.provider===provider).map(o=><option key={o.id} value={o.id} disabled={!o.available}>{o.model}{o.reasoning_effort?` · ${o.reasoning_effort} reasoning`:''}{!o.available?' · key not configured':''}</option>)}
      </Select></label>
    </div>{!current?.available&&<p className="warning">Select an available, approved model for this role.</p>}</fieldset>;
  })}</div>;
}
