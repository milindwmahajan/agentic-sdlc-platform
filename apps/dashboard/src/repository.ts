import {createContext, useContext} from 'react';
import {csrfToken} from './Auth';
// Each tab binds all API operations to its selected repository; secrets never enter the browser.
export const defaultRepository = 'example/task-tracker-pilot';
const activeRepository =
  sessionStorage.getItem('sdlc.repository') || localStorage.getItem('sdlc.repository') || defaultRepository;
export const selectedRepository = () => activeRepository;
const originalFetch = window.fetch.bind(window);
window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
  const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
  if (url.startsWith('/v1/')) {
    const headers = new Headers(init?.headers || (input instanceof Request ? input.headers : undefined));
    if (!headers.has('x-sdlc-repository') && !url.startsWith('/v1/repositories') && !url.startsWith('/v1/auth/')) headers.set('x-sdlc-repository', selectedRepository());
    if (csrfToken()) headers.set('x-sdlc-csrf', csrfToken());
    return originalFetch(input, {...init, headers}).then(response => {if (response.status === 401 && !url.startsWith('/v1/auth/')) window.dispatchEvent(new Event('sdlc-session-expired'));return response;});
  }
  return originalFetch(input, init);
};
export function selectRepository(slug:string, prepareNavigation?:()=>void) {
  if (!window.dispatchEvent(new Event('sdlc-repository-changing', {cancelable:true}))) return;
  prepareNavigation?.();
  sessionStorage.setItem('sdlc.repository',slug);
  localStorage.setItem('sdlc.repository',slug);
  window.location.reload();
}

export type PlanApprovalMode = 'manual' | 'auto_when_clear';

export function planApprovalLabel(mode: PlanApprovalMode | undefined): string {
  if (mode === 'auto_when_clear') return 'Clear plans with zero blocking questions can be auto-approved.';
  if (mode === 'manual') return 'Human plan approval is required before implementation.';
  return 'Plan approval follows the repository policy.';
}

export function paidHandoffText(mode: PlanApprovalMode): string {
  return mode === 'auto_when_clear'
    ? 'I authorize paid planning and implementation. Clear plans (0 blocking questions) auto-approve. Merge requires human approval. An invalid implementation format may trigger one extra paid call within the run budget.'
    : 'I authorize paid planning for this approved ticket. Implementation requires human plan approval.';
}

export const DiskBlocked = createContext(false);
export const useDiskBlocked = () => useContext(DiskBlocked);
