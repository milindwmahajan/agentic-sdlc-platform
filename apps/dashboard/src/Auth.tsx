import React, {useEffect, useState} from 'react';
let csrf = '';
export function csrfToken() {return csrf;}
export function AuthGate({children}:{children:React.ReactNode}) {
 const [status,setStatus]=useState<any>(null),[token,setToken]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 async function refresh(){try {const r=await fetch('/v1/auth/status');if(!r.ok)throw new Error('Unable to verify operator access. Retry when the API is available.');const s=await r.json();if(!['local','token'].includes(s.mode))throw new Error('Invalid authentication response.');csrf=s.csrf||'';setStatus(s);}catch(e){setError(String(e));}}
 useEffect(()=>{void refresh();const expire=()=>{csrf='';setStatus({mode:'token',authenticated:false});};window.addEventListener('sdlc-session-expired',expire);return()=>window.removeEventListener('sdlc-session-expired',expire);},[]);
 async function submit(e:React.FormEvent){e.preventDefault();setBusy(true);setError('');try{const r=await fetch('/v1/auth/session',{method:'POST',headers:{'Content-Type':'application/json','X-SDLC-Client':'local-demo'},body:JSON.stringify({token})});const s=await r.json();if(!r.ok)throw new Error(s.detail||'Sign-in failed');csrf=s.csrf;setToken('');setStatus(s);}catch(e){setError(String(e));}finally{setBusy(false);}}
 async function logout(){setBusy(true);try{const r=await fetch('/v1/auth/session',{method:'DELETE',headers:{'X-SDLC-Client':'local-demo'}});if(!r.ok)throw new Error('Sign-out failed. Please retry.');csrf='';setStatus({mode:'token',authenticated:false});}catch(e){setError(String(e));}finally{setBusy(false);}}
 if(!status)return <main className="auth-gate"><h1>Checking operator access</h1>{error&&<><p role="alert">{error}</p><button onClick={()=>void refresh()}>Retry</button></>}</main>;
 if(!status.authenticated)return <main className="auth-gate"><form onSubmit={submit}><h1>Sign in to SDLC Studio</h1><p>Use your operator token to access this workspace.</p><label htmlFor="operator-token">Operator token</label><input id="operator-token" type="password" autoComplete="current-password" value={token} onChange={e=>setToken(e.target.value)} required maxLength={512}/>{error&&<p role="alert">{error}</p>}<button disabled={busy||!token} type="submit">{busy?'Signing in…':'Sign in'}</button></form></main>;
 return <>{status.mode==='token'&&<div className="operator-session"><span>Signed in as {status.actor?.label}</span><button onClick={()=>void logout()} disabled={busy}>Sign out</button>{error&&<p role="alert">{error}</p>}</div>}{children}</>;
}
