import React,{useEffect,useState} from 'react';
export function AuditExport({id}:{id:string}){
 const [error,setError]=useState(''),[busy,setBusy]=useState(false),[exported,setExported]=useState('');
 useEffect(()=>{if(!exported)return;const t=setTimeout(()=>setExported(''),3000);return()=>clearTimeout(t);},[exported]);
 async function download(markdown=false){setBusy(true);setError('');setExported('');try{const r=await fetch(`/v1/runs/${encodeURIComponent(id)}/audit-bundle${markdown?'.md':''}`);if(!r.ok)throw new Error('Unable to export audit evidence. Please retry.');const url=URL.createObjectURL(await r.blob());const a=document.createElement('a');a.href=url;a.download=`sdlc-audit.${markdown?'md':'json'}`;document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);setExported(markdown?'Markdown report':'JSON bundle');}catch(e){setError(String(e));}finally{setBusy(false);}}
 return <div className="audit-export"><button type="button" disabled={busy} onClick={()=>void download()}>Export audit bundle</button> <button type="button" disabled={busy} onClick={()=>void download(true)}>Markdown report</button>{exported&&<span className="helper">Exported {exported} ✓</span>}{error&&<p className="error" role="alert">{error}</p>}</div>;
}
