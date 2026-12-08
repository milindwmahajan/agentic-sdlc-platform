import React from 'react';

type EvidenceItem = {
  kind: string;
  status: string;
  tests: number | null;
  findings?: string[];
  advisories?: string[];
};

type PRSummaryRun = {
  state: string;
  base?: string;
  candidate?: string | null;
  pr?: { url: string; number: number; candidate?: string } | null;
  pr_lifecycle?: { state?: string; head?: string; base?: string; external_head?: boolean };
  merge_policy?: { mode: 'manual' | 'automatic'; revision: number };
  evidence?: EvidenceItem[];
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

  const evidence = run.evidence ?? [];
  const passedChecks = evidence.filter((e) => e.status === 'passed' && e.tests !== 0).length;
  const totalTests = evidence.reduce((sum, e) => sum + (typeof e.tests === 'number' ? e.tests : 0), 0);
  const findingsCount = evidence.reduce((sum, e) => sum + (e.findings?.length ?? 0), 0);
  const advisoriesCount = evidence.reduce((sum, e) => sum + (e.advisories?.length ?? 0), 0);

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
          {evidence.length ? `${passedChecks}/${evidence.length} checks passed` : 'Evidence pending'}
        </strong>
        <span>
          {totalTests > 0 ? `${totalTests} tests executed` : 'No test count reported'}
          {findingsCount > 0 ? ` · ${findingsCount} blocking` : ''}
          {advisoriesCount > 0 ? ` · ${advisoriesCount} advisories` : ''}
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
