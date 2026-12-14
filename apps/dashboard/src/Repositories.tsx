import {ModelSettings,validSelection,type ModelCatalog} from './ModelSettings';
import {Disclosure} from './Disclosure';
import {Select} from "./Select";
import React,{useEffect,useRef,useState} from 'react';
import {defaultRepository,selectedRepository,selectRepository} from './repository';
type StackPreset={value:string;label:string;command:string[]};
type StackSpec={id:string;display_name:string;runtime_status:string;default_allowed_paths:string[];default_test_command:string[];default_lint_command:string[];lint_presets:StackPreset[];preset_summary:string};
type Repo={slug:string;display_name:string;default_branch:string;workspace_root?:string;revision:number;status:string;allowed_paths:string[];protected_paths:string[];stack_adapter:string;test_command:string[];lint_command:string[];merge_mode:string;plan_approval_mode?:string;doctor?:any};
const defaultStacks:StackSpec[]=[
 {id:'python-pytest-ruff',display_name:'Python · pytest + Ruff',runtime_status:'ok',default_allowed_paths:['src/**','tests/test_*.py','README.md','docs/**'],default_test_command:['pytest','tests'],default_lint_command:['ruff','check','.'],lint_presets:[{value:'ruff-root',label:'Ruff · check .',command:['ruff','check','.']},{value:'ruff-src-tests',label:'Ruff · check src tests',command:['ruff','check','src','tests']}],preset_summary:'pytest tests; ruff check . (plus format checking).'},
 {id:'node-typescript',display_name:'Node/TypeScript · node:test',runtime_status:'not_configured',default_allowed_paths:['src/**','tests/**','README.md','docs/**'],default_test_command:['node','--test'],default_lint_command:['node','--check'],lint_presets:[{value:'node',label:'Syntax checks (no type checking)',command:['node','--check']},{value:'tsc',label:'TypeScript · tsc --noEmit',command:['tsc','--noEmit']}],preset_summary:'node --test; node --check or tsc --noEmit. Native TypeScript supports erasable types, not JSX/TSX, path aliases or framework test runners.'},
 {id:'dotnet-xunit',display_name:'.NET 8/9 · xUnit',runtime_status:'not_configured',default_allowed_paths:['src/**','tests/**','README.md','docs/**'],default_test_command:['dotnet','test','--no-build'],default_lint_command:['dotnet','build','--no-restore'],lint_presets:[{value:'dotnet-build',label:'dotnet build --no-restore',command:['dotnet','build','--no-restore']},{value:'dotnet-format',label:'dotnet format --verify-no-changes',command:['dotnet','format','--verify-no-changes','--no-restore']}],preset_summary:'dotnet test --no-build; dotnet build --no-restore or dotnet format --verify-no-changes.'},
 {id:'java-maven-junit',display_name:'Java 21 · Maven + JUnit 5',runtime_status:'not_configured',default_allowed_paths:['src/main/java/**','src/test/java/**','README.md','docs/**'],default_test_command:['mvn','-B','-o','test'],default_lint_command:['mvn','-B','-o','test-compile'],lint_presets:[{value:'mvn-compile',label:'mvn -o test-compile',command:['mvn','-B','-o','test-compile']},{value:'mvn-checkstyle',label:'mvn -o checkstyle:check',command:['mvn','-B','-o','checkstyle:check']}],preset_summary:'mvn -B -o test; mvn -B -o test-compile or checkstyle:check (offline /opt/m2 cache).'},
 {id:'angular-vitest',display_name:'Angular · ngc + Vitest/Jest',runtime_status:'not_configured',default_allowed_paths:['src/**','README.md','docs/**'],default_test_command:['vitest','run'],default_lint_command:['ngc','--noEmit'],lint_presets:[{value:'ngc',label:'Angular · ngc --noEmit',command:['ngc','--noEmit']},{value:'ng-build',label:'Angular · ng build (development)',command:['ng','build','--configuration=development']}],preset_summary:'vitest run or jest --ci; ngc --noEmit or ng build --configuration=development.'}
];
const blank={run_budget_cents:null,model_selection:null,execution_call_limit:null,slug:'',display_name:'',default_branch:'main',workspace_root:'',allowed_paths:['src/**','tests/test_*.py','README.md','docs/**'],protected_paths:[],stack_adapter:'python-pytest-ruff',test_command:['pytest','tests'],lint_command:['ruff','check','.'],merge_mode:'manual',plan_approval_mode:'manual'};
function detailMessage(v:any):string{
 if(typeof v?.detail==='string')return v.detail;
 if(Array.isArray(v?.detail)&&v.detail.length){
  return v.detail.map((e:any)=>{
   const loc=Array.isArray(e?.loc)?e.loc.filter((p:any)=>p!=='body').join('.'):'';
   const msg=typeof e?.msg==='string'?e.msg.replace(/^Value error,\s*/,''):JSON.stringify(e);
   return loc?`${loc}: ${msg}`:msg;
  }).join('; ');
 }
 return 'Invalid repository settings. Use safe paths and supported presets.';
}
async function api(path='',body?:any,method='POST'){const r=await fetch('/v1/repositories'+path,body?{method,headers:{'content-type':'application/json','x-sdlc-client':'local-demo'},body:JSON.stringify(body)}:{});const v=await r.json();if(!r.ok)throw new Error(detailMessage(v));return v;}
export function Repositories({mode="workspace",onManage,initialSlug}:{mode?:"compact"|"workspace";onManage?:()=>void;initialSlug?:string}){const [repos,setRepos]=useState<Repo[]>([]),[stacks,setStacks]=useState<StackSpec[]>(defaultStacks),[draft,setDraft]=useState<any>(blank),[item,setItem]=useState<Repo|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[hideDisabled,setHideDisabled]=useState(false);
 const [invalidBudget,setInvalidBudget]=useState(false);
 const [catalog,setCatalog]=useState<ModelCatalog|null>(null);
 const [defaults,setDefaults]=useState<Record<string,string>>({});
 const [scan,setScan]=useState<{head_sha:string;candidates:{workspace_root:string;stack_adapter:string;markers:string[]}[]}|null>(null);
 useEffect(()=>{
   if(mode!=="workspace")return;
   const controller=new AbortController();
   fetch("/v1/model-profile",{signal:controller.signal}).then(r=>r.json()).then(v=>{
     if(v.catalog?.roles && v.catalog?.options){
       setCatalog(v.catalog);
       setDefaults((v.project_override?v.global_selection:v.selection)??v.catalog.defaults);
     }
   }).catch(()=>setCatalog(null));
   return ()=>controller.abort();
 },[mode]);
 function chooseStack(spec:StackSpec,root:string){
   const clean=root.trim().replace(/^\/+|\/+$/g,'');
   setDraft({...draft,workspace_root:clean,stack_adapter:spec.id,test_command:[...spec.default_test_command],lint_command:[...spec.default_lint_command],allowed_paths:spec.default_allowed_paths.map(p=>clean?clean+'/'+p:p)});
 }
 async function discover(){
   if(!item)return;
   setBusy(true);setError('');setScan(null);
   try{
     const result=await api('/discover',{slug:item.slug,expected_revision:item.revision});
     if(!Array.isArray(result.candidates))throw new Error("Unable to read workspace suggestions.");
     setScan(result);
   }catch(e){setError((e as Error).message);}finally{setBusy(false);}
 }
 const didAutoSelect=useRef(false);
 const didSelectInitial=useRef<string|undefined>(undefined);
 async function load(){try{const data=await api();const list=Array.isArray(data)?data:[];setRepos(list);if(mode==="compact"&&!didAutoSelect.current){didAutoSelect.current=true;if(!sessionStorage.getItem('sdlc.repository')&&!localStorage.getItem('sdlc.repository')){const readyRepo=list.find(r=>r.status==='ready'&&r.slug!==defaultRepository&&!r.doctor?.seeded)||(!list.some(r=>r.slug===defaultRepository)?list.find(r=>r.status==='ready'):undefined);if(readyRepo)selectRepository(readyRepo.slug);}}if(mode==="workspace"){window.dispatchEvent(new Event("sdlc-repositories-updated"));api('/stacks').then(s=>{if(Array.isArray(s)&&s.length>0&&s[0]?.id)setStacks(s);}).catch(()=>{});}}catch(e){setError((e as Error).message||String(e));}}
 useEffect(()=>{void load();const refresh=()=>{void load();};if(mode==="compact")window.addEventListener("sdlc-repositories-updated",refresh);return()=>window.removeEventListener("sdlc-repositories-updated",refresh);},[mode]);
 useEffect(()=>{if(mode!=="workspace")return;if(!initialSlug){didSelectInitial.current=undefined;return;}if(didSelectInitial.current===initialSlug)return;const match=repos.find(r=>r.slug===initialSlug);if(match){didSelectInitial.current=initialSlug;choose(match);}},[mode,initialSlug,repos]);
 function choose(r:Repo){setInvalidBudget(false);setScan(null);setItem(r);setDraft(Object.fromEntries(Object.keys(blank).map(k=>[k,(r as any)[k]??(blank as any)[k]])));setError('');}
 async function save(){if(!item&&!draft.slug.trim()){setError('Select an onboarded repository above to edit its settings, or enter a GitHub owner/repository and display name to onboard a new one.');return;}setBusy(true);setError('');try{const r=await api('',{...draft,...(item?{expected_revision:item.revision}:{})},item?'PUT':'POST');choose(r);await load();}catch(e){setError((e as Error).message||String(e));}finally{setBusy(false);}}
 async function doctor(){if(!item)return;setBusy(true);setError('');try{const r=await api('/preflight',{slug:item.slug,expected_revision:item.revision,baseline:true});choose(r);await load();}catch(e){setError(String(e));}finally{setBusy(false);}}
 async function disable(){if(!item)return;setBusy(true);try{const r=await api('/disable',{slug:item.slug,expected_revision:item.revision});choose(r);await load();}catch(e){setError(String(e));}finally{setBusy(false);}}
 const activeStack=stacks.find(s=>s.id===draft.stack_adapter)||stacks[0]||defaultStacks[0];
 const showPresetSelect=activeStack.id!=='python-pytest-ruff'&&activeStack.lint_presets.length>1;
 const currentPresetValue=activeStack.lint_presets.find(p=>JSON.stringify(p.command)===JSON.stringify(draft.lint_command))?.value||activeStack.lint_presets[0]?.value||'';
 const repoDirty=!!item&&Object.keys(blank).some(k=>JSON.stringify(draft[k])!==JSON.stringify((item as any)[k]??(blank as any)[k]));
 const disabledCount=repos.filter(r=>r.status==='disabled').length;
 const displayedRepos=hideDisabled?repos.filter(r=>r.status!=='disabled'||r.slug===item?.slug):repos;
 return <section aria-label="Repository workspace" className={mode==="compact"?"repository-switcher":"panel repository-workspace"}>
 {mode==="compact"&&<div className="actions"><label><span className="repository-label">Active repository</span><Select aria-label="Active repository" value={selectedRepository()} onChange={e=>selectRepository(e.target.value)}>{!repos.some(r=>r.slug===selectedRepository())&&<option>{selectedRepository()}</option>}{repos.filter(r=>r.status==='ready'||r.slug===selectedRepository()).map(r=><option key={r.slug} value={r.slug} disabled={r.status!=='ready'}>{r.slug}</option>)}</Select></label><button aria-label="Manage Repositories" onClick={onManage}>Manage</button></div>}
 {mode==="workspace"&&<><h2>Repositories &amp; Repo Doctor</h2><p>Onboard a supported repository without JSON edits or container rebuilds. Preflight uses no model tokens. Baseline tests run offline as a non-root user. Merge remains manual.</p>
 {error&&<p className="error" role="alert">{error}</p>}<div className="actions"><button disabled={busy} onClick={()=>{setInvalidBudget(false);setScan(null);setItem(null);setDraft({...blank});}}>Onboard repository</button>{disabledCount>0&&<label><input type="checkbox" checked={hideDisabled} onChange={e=>setHideDisabled(e.target.checked)}/>Hide disabled ({disabledCount})</label>}</div>
 <nav aria-label="Onboarded repositories">{displayedRepos.map(r=><button key={r.slug} disabled={busy} title={r.slug} aria-current={item?.slug===r.slug?'true':undefined} onClick={()=>choose(r)}><span>{r.display_name} · {r.status} · v{r.revision}</span><small>{r.slug}</small></button>)}</nav>
 {item?<p className="helper">Editing <strong>{item.slug}</strong> (revision {item.revision}). Click <strong>Onboard repository</strong> to add a new repository instead.</p>:<p className="helper">Onboarding a new repository. To edit settings on an existing repository, select it from the list above first.</p>}
 <div className="repo-form-grid">
 <label>GitHub owner/repository<input aria-label="GitHub repository slug" disabled={!!item||busy} value={draft.slug} onChange={e=>setDraft({...draft,slug:e.target.value})}/></label>
 <label>Display name<input aria-label="Repository display name" value={draft.display_name} onChange={e=>setDraft({...draft,display_name:e.target.value})}/></label>
 <label>Default branch<input aria-label="Repository default branch" value={draft.default_branch} onChange={e=>setDraft({...draft,default_branch:e.target.value})}/></label>
 <label>Execution stack<Select aria-label="Repository execution stack" value={draft.stack_adapter} disabled={busy} onChange={e=>chooseStack(stacks.find(s=>s.id===e.target.value)||defaultStacks[0],draft.workspace_root)}>{stacks.map(s=><option key={s.id} value={s.id}>{s.display_name}</option>)}</Select></label>
 {showPresetSelect&&<label>{activeStack.id==='node-typescript'?'Node verification preset':`${activeStack.display_name} verification preset`}<Select aria-label={activeStack.id==='node-typescript'?'Node verification preset':`${activeStack.display_name} verification preset`} value={currentPresetValue} onChange={e=>{const preset=activeStack.lint_presets.find(p=>p.value===e.target.value);if(preset)setDraft({...draft,lint_command:[...preset.command]});}}>{activeStack.lint_presets.map(p=><option key={p.value} value={p.value}>{p.label}</option>)}</Select></label>}
 <label>Plan approval policy<Select aria-label="Repository plan approval policy" value={draft.plan_approval_mode||'manual'} onChange={e=>setDraft({...draft,plan_approval_mode:e.target.value})}><option value="manual">Manual approval required (default)</option><option value="auto_when_clear">Auto-approve clear plans (0 blocking questions)</option></Select></label>
 </div>
 <section className="project-settings" aria-label="Technology discovery">
   <div className="section-title"><h3>Technology discovery</h3>
   <button disabled={!item||busy||invalidBudget||repoDirty||item.status==="disabled"} onClick={discover}>Scan repository</button></div>
   <p className="helper">{!item||repoDirty?"Save a draft to scan the selected branch. ":""}Reads file names only. No model calls or repository changes.</p>
   <p>Selected runtime · <strong>{activeStack.runtime_status==="ok"?"Available":"Setup required"}</strong> · {draft.workspace_root||"Repository root"}</p>
   {scan&&<div role="status"><p>Commit {scan.head_sha.slice(0,8)} · {scan.candidates.length} suggestions. Applying a suggestion resets the verification preset and allowed paths. Review before saving.</p>
   {scan.candidates.map(c=>{
     const spec=stacks.find(s=>s.id===c.stack_adapter);
     return spec&&<div className="project-suggestion" key={c.workspace_root+':'+spec.id}>
       <div><strong>{c.workspace_root||"Repository root"} · {spec.display_name}</strong>
       <p className="helper">{c.markers.join(", ")} · {spec.runtime_status==="ok"?"Runtime available":"Runtime setup required"}</p></div>
       <button disabled={busy} aria-label={'Use '+spec.display_name+' in '+(c.workspace_root||'root')} onClick={()=>chooseStack(spec,c.workspace_root)}>Use stack</button>
     </div>
   })}</div>}
 </section>
 <section className="project-settings" aria-label="Project AI settings">
   <h3>Project AI settings</h3>
   <div className="repo-form-grid">
    <label>Agent models<Select aria-label="Project model profile" disabled={busy} value={draft.model_selection?"project":"global"} onChange={e=>setDraft({...draft,model_selection:e.target.value==="project"?{...defaults}:null})}>
     <option value="global">Inherit global defaults</option><option disabled={!catalog} value="project">Customize for this repository</option>
    </Select></label>
    <label>Execution calls per run<Select aria-label="Execution calls per run" disabled={busy} value={draft.execution_call_limit??""} onChange={e=>setDraft({...draft,execution_call_limit:e.target.value?Number(e.target.value):null})}>
     <option value="">Use operator limit</option>{[5,6,7,8,9,10].map(n=><option key={n} value={n}>Up to {n} calls</option>)}
    </Select></label>
    <label>Run budget (USD, optional)<input type="number" aria-label="Run budget in USD" min="0.01" max="10000" step="0.01" placeholder="No dollar limit" disabled={busy} key={(item?.slug??"new")+":"+item?.revision}
       defaultValue={draft.run_budget_cents==null?"":draft.run_budget_cents/100}
       onChange={e=>{setInvalidBudget(!e.target.validity.valid);setDraft({...draft,run_budget_cents:e.target.value===""?null:Math.round(Number(e.target.value)*100)});}}/></label>
    {invalidBudget&&<p role="alert">Enter $0.01 to $10,000 with at most two decimal places or leave the budget empty.</p>}
   </div>
   <p className="helper">Five calls cover planning, implementation, tests and two reviews. Additional calls allow corrections. The lower operator limit always applies. The optional USD limit reserves estimated costs for execution first, then plan discussions. Models without reference pricing are blocked when a limit is set. Epic design and probes are separate. Provider invoices can differ.</p>
   {!catalog&&<p className="helper">Model catalog unavailable. Check the live worker in System health.</p>}
   {draft.model_selection&&catalog&&<ModelSettings catalog={catalog} disabled={busy} selection={draft.model_selection} onChange={model_selection=>setDraft({...draft,model_selection})}/>}
 </section>
 <p><strong>Safety policy:</strong> CI, secrets, containers and dependency files stay protected. Review path permissions before saving.</p><Disclosure key={item?.slug||'new'} title="Advanced path permissions" attention={!!error}>
 <label>Workspace subdirectory (optional, for monorepos)<input aria-label="Repository workspace subdirectory" placeholder="e.g. backend or services/billing" disabled={busy} value={draft.workspace_root} onChange={e=>{const ws=e.target.value;const spec=stacks.find(s=>s.id===draft.stack_adapter)||defaultStacks[0];const clean=ws.trim().replace(/^\/+|\/+$/g,'');setDraft({...draft,workspace_root:ws,...(!item?{allowed_paths:spec.default_allowed_paths.map(p=>clean?`${clean}/${p}`:p)}:{})});}}/></label>
 <label>Allowed paths (one glob or prefix per line)<textarea aria-label="Repository allowed paths" value={draft.allowed_paths.join('\n')} onChange={e=>setDraft({...draft,allowed_paths:e.target.value.split('\n').filter(Boolean)})}/></label>
 <label>Additional protected paths<textarea aria-label="Repository protected paths" value={draft.protected_paths.join('\n')} onChange={e=>setDraft({...draft,protected_paths:e.target.value.split('\n').filter(Boolean)})}/></label>
 </Disclosure>
 <p>Fixed presets: {activeStack.preset_summary} Shell commands are not accepted. npm scripts are also blocked. CI, containers, secrets, manifests, lockfiles and existing tests remain protected. Dependencies must be available in the installed trusted runtime.</p>
 <div className="actions"><button className={!item||repoDirty?'primary':undefined} disabled={busy||invalidBudget||!!(draft.model_selection&&catalog&&!validSelection(catalog,draft.model_selection))} onClick={save}>Save repository draft</button>{item&&<><button className={!repoDirty&&item.status==='draft'?'primary':undefined} disabled={busy||invalidBudget||item.status==='disabled'||repoDirty} onClick={doctor}>{busy?'Checking repository…':'Run Preflight Check'}</button><button disabled={busy||item.status==='disabled'} onClick={disable}>Disable repository</button></>}</div>
 {repoDirty&&<p className="helper">Save repository draft before running preflight.</p>}
 {item&&<p>Repository status: <strong>{item.status}</strong> · revision {item.revision}. Editing invalidates readiness.</p>}
 {item?.doctor&&<section aria-label="Repository capability matrix"><h3>Preflight results</h3><p>{item.doctor.message}</p>{item.doctor.head_sha&&<p>HEAD: <code>{item.doctor.head_sha}</code></p>}<table><thead><tr><th>Capability</th><th>Purpose</th><th>Result</th></tr></thead><tbody>{(item.doctor.capabilities||[]).map((c:any)=><tr key={c.name}><td>{c.name}</td><td>{c.required?'Required for Ticket-to-PR':'Optional: publishing / auto-merge'}</td><td>{c.status}{c.message&&<p>{c.message}</p>}</td></tr>)}</tbody></table>{(item.doctor.checks||[]).map((c:any,i:number)=><p key={i}>{c.name}: {c.status} {c.message}</p>)}{(item.doctor.baseline||[]).map((e:any)=><details key={e.kind}><summary>{e.kind}: {e.status} ({e.tests??'lint'} tests)</summary><pre>{e.summary}</pre></details>)}</section>}
 </>}
 </section>;
}
