import {Select} from "./Select";
import React from 'react';
export type ModelOption = {
  id: string;
  provider: string;
  model: string;
  reasoning_effort?: string;
  endpoint_id?: string;
  endpoint_name?: string;
  display_label?: string;
  custom?: boolean;
  custom_id?: string;
  available: boolean;
};
export type ProviderSummary = {
  id: string;
  label: string;
  configured: boolean;
  endpoint_id?: string;
  base_url?: string;
  auth_required?: boolean;
};
export type ModelEndpoint = {
  id: string;
  display_name: string;
  base_url: string;
  auth_required: boolean;
};
export type CustomModel = {
  id: string;
  provider: string;
  model: string;
  reasoning_effort?: string;
  endpoint_id?: string;
  display_label?: string;
};
export type ModelCatalog = {
  options: ModelOption[];
  defaults: Record<string, string>;
  roles: string[];
  providers?: ProviderSummary[];
  endpoints?: ModelEndpoint[];
  custom_models?: CustomModel[];
};
export const roleNames:Record<string,string> = {planner:'Analysis & planning',implementer:'Development & repair',test_author:'Independent tests',code_review:'Code review',security_review:'Security review'};
export const providerNames:Record<string,string> = {
  openai: 'OpenAI',
  anthropic: 'Anthropic (Claude)',
  gemini: 'Google Gemini',
  openai_compatible: 'OpenAI-Compatible',
};
export function validSelection(catalog:ModelCatalog|null,selection:Record<string,string>) {
  return !!catalog && catalog.roles.every(role => catalog.options.some(o=>o.id===selection[role]&&o.available));
}
export function roleFitnessHint(role:string, option?:ModelOption): string {
  if (!option || role === 'planner') return '';
  if (/\b(flash|mini|nano|haiku)\b/i.test(option.model)) {
    return 'Lightweight model selected for a coding or review role. Works best on Analysis & planning; consider Claude Sonnet, GPT-5.4, or Gemini Pro here to avoid schema or test-authoring failures.';
  }
  return '';
}
export function ModelSettings({catalog,selection,onChange,disabled=false}:{catalog:ModelCatalog;selection:Record<string,string>;onChange:(value:Record<string,string>)=>void;disabled?:boolean}) {
  return <div className="model-settings">{catalog.roles.map(role=>{
    const current=catalog.options.find(o=>o.id===selection[role]);
    const provider=current?.provider ?? '';
    const providers=[...new Set(catalog.options.map(o=>o.provider))];
    const hint=roleFitnessHint(role,current);
    return <fieldset key={role} disabled={disabled}><legend>{roleNames[role] ?? role}</legend><div className="model-fields">
      <label>Provider for {roleNames[role] ?? role}<Select aria-label={`Provider for ${roleNames[role] ?? role}`} value={provider} onChange={e=>{const next=catalog.options.find(o=>o.provider===e.target.value&&o.available);onChange({...selection,[role]:next?.id??''});}}>
        {!provider&&<option value="">Choose provider</option>}{providers.map(p=><option key={p} value={p} disabled={!catalog.options.some(o=>o.provider===p&&o.available)}>{providerNames[p] ?? p}</option>)}
      </Select></label>
      <label>Model for {roleNames[role] ?? role}<Select aria-label={`Model for ${roleNames[role] ?? role}`} value={current?.id??''} onChange={e=>onChange({...selection,[role]:e.target.value})}>
        {!current&&<option value="">Choose an approved model</option>}{catalog.options.filter(o=>o.provider===provider).map(o=><option key={o.id} value={o.id} disabled={!o.available}>{o.display_label || o.model}{o.endpoint_name ? ` (${o.endpoint_name})` : ''}{o.reasoning_effort?` · ${o.reasoning_effort} reasoning`:''}{!o.available?' · key not configured':''}</option>)}
      </Select></label>
    </div>{hint&&<p className="helper role-fitness-hint">{hint}</p>}{!current?.available&&<p className="warning">Select an available, approved model for this role.</p>}</fieldset>;
  })}</div>;
}
