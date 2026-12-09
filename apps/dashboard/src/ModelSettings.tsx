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
export function balancedPreset(catalog: ModelCatalog): Record<string, string> {
  const avail = catalog.options.filter((o) => o.available);
  const pick = (patterns: RegExp[]) => {
    for (const pat of patterns) {
      const hit = avail.find((o) => pat.test(o.model));
      if (hit) return hit.id;
    }
    return avail[0]?.id ?? '';
  };
  const plannerId = pick([/flash/i, /mini/i, /4\.1/i]);
  const frontierId = pick([/claude-sonnet/i, /gpt-5\.4/i, /gemini-2\.5-pro/i, /claude-opus/i]);
  return Object.fromEntries(
    catalog.roles.map((r) => [r, (r === 'planner' ? plannerId : frontierId) || catalog.defaults[r] || '']),
  );
}
export function qualityPreset(catalog: ModelCatalog): Record<string, string> {
  const avail = catalog.options.filter((o) => o.available);
  const rank = [/claude-opus/i, /gpt-5\.4/i, /claude-sonnet/i, /gemini-2\.5-pro/i];
  let best = '';
  for (const pat of rank) {
    const hit = avail.find((o) => pat.test(o.model));
    if (hit) { best = hit.id; break; }
  }
  return Object.fromEntries(catalog.roles.map((r) => [r, best || catalog.defaults[r] || '']));
}
export function ModelSettings({catalog,selection,onChange,disabled=false}:{catalog:ModelCatalog;selection:Record<string,string>;onChange:(value:Record<string,string>)=>void;disabled?:boolean}) {
  const providersList: ProviderSummary[] = catalog.providers ?? [
    { id: 'openai', label: providerNames.openai, configured: catalog.options.some((o) => o.provider === 'openai' && o.available) },
    { id: 'anthropic', label: providerNames.anthropic, configured: catalog.options.some((o) => o.provider === 'anthropic' && o.available) },
    { id: 'gemini', label: providerNames.gemini, configured: catalog.options.some((o) => o.provider === 'gemini' && o.available) },
  ];
  return <div className="model-settings">
    <div className="provider-status-strip" aria-label="Provider connection status">
      {providersList.map((p) => (
        <span key={p.endpoint_id || p.id} className={`badge ${p.configured ? 'priority-low' : ''}`}>
          {p.label}: {p.configured ? 'Configured' : 'No key'}
        </span>
      ))}
    </div>
    {catalog.roles.map(role=>{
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
