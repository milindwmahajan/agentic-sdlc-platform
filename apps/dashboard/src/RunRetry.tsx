import React, {useState} from 'react';
import {defaultRepository} from './repository';

export function RunRetry({
  run,
  online,
  busy = false,
  onOpenRun,
}: {
  run: {
    id: string;
    revision: number;
    reserved?: number;
    operations?: {outcome:string}[];
    mode?: string;
    state: string;
    pr?: unknown;
    recovery_run_id?: string;
    repository?: string;
  };
  online: boolean;
  busy?: boolean;
  onOpenRun: (id: string) => void;
}) {
  const [confirmed, setConfirmed] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  if (run.mode !== 'live' || run.pr || !['needs_attention', 'expired', 'cancelled'].includes(run.state)) {
    return null;
  }
  const key = `${run.id}:${run.revision}`;
  if (run.recovery_run_id) {
    return (
      <div className="approval" role="region" aria-label="Retry failed run">
        <p>Retry attempt queued: <code>{run.recovery_run_id}</code></p>
        <button type="button" className="primary" onClick={() => onOpenRun(run.recovery_run_id!)}>
          Open retry run →
        </button>
      </div>
    );
  }
  if (run.reserved || run.operations?.some(op=>op.outcome==="unconfirmed")) {
    return <p className="warning">Retry paused. Check provider usage and GitHub for an existing PR before authorizing new work. Review the audit bundle for the operation history.</p>;
  }
  async function submitRetry() {
    if (confirmed !== key || submitting || busy || !online) return;
    setSubmitting(true);
    setError('');
    try {
      const response = await fetch(`/v1/runs/${encodeURIComponent(run.id)}/retry`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-SDLC-Client': 'local-demo',
          'x-sdlc-repository': run.repository || defaultRepository,
        },
        body: JSON.stringify({expected_revision: run.revision, confirmed: true}),
      });
      const result = await response.json();
      if (!response.ok) {
        throw Error(
          typeof result.detail === 'string'
            ? result.detail
            : 'Retry was rejected; refresh and inspect the run.',
        );
      }
      setConfirmed(null);
      onOpenRun(result.id);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSubmitting(false);
    }
  }
  return (
    <div className="approval" role="region" aria-label="Retry failed run">
      <p>Retry this stopped run using current model configuration while keeping the same approved ticket revision.</p>
      {error && <p className="error" role="alert">{error}</p>}
      <label className="paid-confirm">
        <input
          type="checkbox"
          checked={confirmed === key}
          onChange={(e) => setConfirmed(e.target.checked ? key : null)}
        />
        I authorize paid planning for a fresh retry attempt using current model settings (preserves approved ticket revision).
      </label>
      <button
        type="button"
        className="primary"
        disabled={submitting || busy || !online || confirmed !== key}
        onClick={() => void submitRetry()}
      >
        {submitting ? 'Queuing retry…' : 'Retry attempt'}
      </button>
    </div>
  );
}
