import React from 'react';

export type LocalVerification = {
  candidate: string;
  verified: boolean;
  passed_checks: number;
  required_checks: number;
  tests: number;
  advisories: number;
};

type PRSummaryRun = {
  state: string;
  base?: string;
  candidate?: string | null;
  pr?: { url: string; number: number; candidate?: string } | null;
  pr_lifecycle?: { state?: string; head?: string; base?: string; external_head?: boolean };
  merge_policy?: { mode: 'manual' | 'automatic'; revision: number };
  local_verification?: LocalVerification;
};

const prStateLabel: Record<string, string> = {
  pr_opened: 'Opened',
  pr_open_clean: 'Open & clean',
  pr_behind_base: 'Behind base',
  pr_conflicted: 'Conflicted',
  pr_status_pending: 'Checks pending',
  pr_merged: 'Merged',
  merged: 'Merged',
  pr_closed_unmerged: 'Closed unmerged',
  awaiting_checks: 'Awaiting checks',
  merging: 'Merging',
  merge_unconfirmed: 'Merge unconfirmed',
};

export function PRSummary({ run }: { run: PRSummaryRun }) {
  if (!run.pr) return null;

  const verification = run.local_verification;
  const observedHead = run.pr_lifecycle?.head;

  const lifecycleKey = run.pr_lifecycle?.state || run.state;
  const statusText = prStateLabel[lifecycleKey] || lifecycleKey.replaceAll('_', ' ');
  const headSha = (run.pr_lifecycle?.head || run.pr.candidate || run.candidate || '').slice(0, 7);
  const baseSha = (run.pr_lifecycle?.base || run.base || '').slice(0, 7);
  const safePrUrl = /^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/pull\/\d+$/.test(run.pr.url)
    ? run.pr.url
    : null;

  return (
    <section className="pr-summary-grid" aria-label="Pull request summary">
      <div className="pr-summary-tile">
        <small>PULL REQUEST</small>
        <strong>
          PR #{run.pr.number} · {statusText}
        </strong>
        <span>
          {headSha ? (
            <>
              Head <code>{headSha}</code>
              {baseSha ? (
                <>
                  {' '}
                  ← Base <code>{baseSha}</code>
                </>
              ) : null}
            </>
          ) : (
            'Branch refs recorded'
          )}
        </span>
      </div>

      <div className="pr-summary-tile">
        <small>LOCAL VERIFICATION</small>
        <strong>
          {verification ? `${verification.passed_checks}/${verification.required_checks} required checks passed` : 'Evidence unavailable'}
        </strong>
        {verification && <span>
          Candidate <code>{verification.candidate.slice(0, 7)}</code>
          {observedHead && observedHead !== verification.candidate && ' · PR head differs'}
          {!verification.verified && ' · Verification incomplete'}
        </span>}
        <span>
          {verification?.tests ? `${verification.tests} tests executed` : 'No verified test count reported'}
          {verification && verification.advisories > 0 && ` · ${verification.advisories} ${verification.advisories === 1 ? 'advisory' : 'advisories'}`}
        </span>
      </div>

      <div className="pr-summary-tile">
        <small>MERGE GATE</small>
        <strong>
          {run.merge_policy?.mode === 'automatic' ? 'Policy-gated auto-merge' : 'Manual merge'}
        </strong>
        {safePrUrl ? (
          <a href={safePrUrl} target="_blank" rel="noopener noreferrer">
            Open PR on GitHub ↗
          </a>
        ) : (
          <span>GitHub review required</span>
        )}
      </div>
    </section>
  );
}
