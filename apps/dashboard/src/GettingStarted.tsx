import React from 'react';
import {planApprovalLabel, type PlanApprovalMode} from './repository';

type GuideWorkspace = 'epics' | 'backlog' | 'tickets' | 'repositories' | 'models';

type Props = {
  liveReady: boolean;
  liveReason: string;
  activeRepo: string;
  approvalMode?: PlanApprovalMode;
  onStartSimulation: () => void;
  onOpenWorkspace: (workspace: GuideWorkspace) => void;
  onDismiss: () => void;
};

export function GettingStarted({
  liveReady,
  liveReason,
  activeRepo,
  approvalMode,
  onStartSimulation,
  onOpenWorkspace,
  onDismiss,
}: Props) {
  return (
    <section id="quick-start-guide" tabIndex={-1} className="panel getting-started" aria-label="Getting started guide">
      <div className="section-title">
        <div>
          <h2>Start here — how SDLC Studio works</h2>
          <p>
            Try a free simulation first, or connect a repository and model provider for live PR delivery.
            Simulations let you practice approving a plan without starting paid work.
          </p>
        </div>
        <button type="button" onClick={onDismiss}>
          Dismiss guide
        </button>
      </div>
      <div className="quickstart-grid">
        <article className="quickstart-card">
          <div className="readiness-row">
            <span className="readiness-dot" aria-hidden="true">1</span>
            <h3>Try safely (No cost)</h3>
          </div>
          <p>
            Fixture simulations walk through planning, plan discussion, verification, and review without spending model credits or touching GitHub.
          </p>
          <div className="actions">
            <button type="button" className="primary" onClick={onStartSimulation}>
              Start a free simulation
            </button>
            <button type="button" onClick={() => onOpenWorkspace('epics')}>
              Create an epic
            </button>
          </div>
        </article>

        <article className="quickstart-card">
          <div className="readiness-row">
            <span className={liveReady ? 'readiness-dot ready' : 'readiness-dot attention'} aria-hidden="true">
              {liveReady ? '✓' : '2'}
            </span>
            <h3>Workspace readiness</h3>
          </div>
          <p>
            Active repo: <code>{activeRepo}</code>
          </p>
          <p className="helper">
            {liveReady ? 'Live runner ready for paid runs.' : liveReason}
          </p>
          <p className="helper">
            {planApprovalLabel(approvalMode)}
          </p>
          <div className="actions">
            <button type="button" onClick={() => onOpenWorkspace('repositories')}>
              Manage repositories
            </button>
            <button type="button" onClick={() => onOpenWorkspace('models')}>
              Configure models
            </button>
          </div>
        </article>

        <article className="quickstart-card">
          <div className="readiness-row">
            <span className="readiness-dot" aria-hidden="true">
              3
            </span>
            <h3>Pick your workflow</h3>
          </div>
          <ul className="quickstart-chooser">
            <li>
              <strong>Multi-ticket goal:</strong>{' '}
              <button type="button" className="link-button" onClick={() => onOpenWorkspace('epics')}>
                Open Epics &amp; Queue
              </button>
            </li>
            <li>
              <strong>Single requirement:</strong>{' '}
              <button type="button" className="link-button" onClick={() => onOpenWorkspace('backlog')}>
                Open Backlog
              </button>
            </li>
            <li>
              <strong>Existing GitHub issue:</strong>{' '}
              <button type="button" className="link-button" onClick={() => onOpenWorkspace('tickets')}>
                Open Ticket intake
              </button>
            </li>
          </ul>
        </article>
      </div>
    </section>
  );
}
