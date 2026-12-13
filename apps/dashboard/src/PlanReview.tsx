import React, { useState } from "react";

type PlanRun = {
  budget?: number;
  merge_policy?: {mode:"manual"|"automatic";revision:number};
  task_contract?: string;
  model_config?: {roles: Record<string, {provider: string; model: string}>};
  mode?: string; state: string; generation: number; plan: string[] | null; plan_digest: string | null;
  discussion_enabled?: boolean; discussion_budget?: number; discussion_spent?: number; questions?: string[];
  discussion?: { role: string; message: string; change_summary?: string; version: number; timestamp: string }[];
  plan_versions?: { version: number; plan: string[]; questions: string[]; digest: string }[];
};
type Props = {run: PlanRun; busy: boolean; online: boolean; act: (action: string, extra?: Record<string, unknown>) => Promise<boolean>};

export function PlanReview({ run, busy, online, act }: Props) {
  const [message, setMessage] = useState("");
  const [confirmed, setConfirmed] = useState<string | null>(null);
  const waiting = run.state === "awaiting_plan_approval";
  const responding = run.state === "discussing_plan";
  const live = run.mode === "live";
  const remaining = Math.max(0, (run.discussion_budget ?? 0) - (run.discussion_spent ?? 0));
  const questions = run.questions ?? [];
  const groups = [
    { title: "Implementation steps", prefix: "", items: (run.plan ?? []).filter(p => !/^(Decision:|Risk:|AC-\d+:)/.test(p)) },
    { title: "Decisions & assumptions", prefix: "Decision: ", items: (run.plan ?? []).filter(p => p.startsWith("Decision:")) },
    { title: "Risks to review", prefix: "Risk: ", items: (run.plan ?? []).filter(p => p.startsWith("Risk:")) },
    { title: "Acceptance coverage", prefix: "", items: (run.plan ?? []).filter(p => /^AC-\d+:/.test(p)) },
  ];
  async function send(e: React.FormEvent) {
    e.preventDefault();
    if (await act("discuss_plan", { message: message.trim(), plan_digest: run.plan_digest })) {
      setMessage(""); setConfirmed(null);
    }
  }
  return <section id="plan-review" className="panel plan-review" aria-label="Plan review">
    <div className="section-title"><h2>Review the plan together</h2><span>Plan version {run.generation}</span></div>
    <p>Check the approach, decisions, and acceptance coverage before implementation starts.</p>
    {live && run.discussion_enabled && <p><a href="#plan-discussion">Ask a question or request a change ↓</a></p>}
    {run.merge_policy && <p className={run.merge_policy.mode==="automatic"?"warning":"helper"}><strong>{run.merge_policy.mode==="automatic"?"Automatic merge authorized by this plan":"Manual merge required"}</strong>{run.merge_policy.mode==="automatic"&&" — approving allows the controller to merge this candidate after independent reviews, GitHub checks and repository rules pass. Deployment success is separate."}</p>}
    {run.task_contract && <p>Verification contract: <strong>{run.task_contract}</strong>. Independent tests and existing regression checks are required.</p>}
    {run.model_config && <details><summary>Provider and model configuration for this plan</summary><ul>{Object.entries(run.model_config.roles).map(([role, c]) => <li key={role}>{role.replaceAll("_", " ")}: {c.provider} / {c.model}</li>)}</ul></details>}
    {questions.length > 0 && <div className="warning" role="status"><strong>Answers needed before approval</strong><ul>{questions.map((q, i) => <li key={i}>{q}</li>)}</ul><p>Reply below to clarify these points. The planner must resolve them before you can approve.</p></div>}
    <div className="plan-groups">{groups.filter(g => g.items.length).map(g => <div key={g.title}><h3>{g.title}</h3><ol className="plan">{g.items.map((p, i) => <li key={i}>{g.prefix ? p.slice(g.prefix.length) : p}</li>)}</ol></div>)}</div>
    {(run.plan_versions?.length ?? 0) > 1 && <details className="plan-history"><summary>Previous plan versions ({run.plan_versions!.length - 1})</summary>{run.plan_versions!.slice(0, -1).map(v => <details key={v.version}><summary>Version {v.version} · superseded</summary><ol>{v.plan.map((p, i) => <li key={i}>{p}</li>)}</ol>{v.questions.map((q, i) => <p key={i}>{q}</p>)}</details>)}</details>}
    {live && run.discussion_enabled && <div id="plan-discussion" className="plan-discussion">
      <div className="section-title"><h3>Discuss before you approve</h3><span>{remaining} of {run.discussion_budget} replies remaining</span></div>
      <p>Ask why, suggest an in-scope change, or answer the planner’s questions. Changes to the requirement or acceptance criteria need a new run.</p>
      <div className="discussion-thread" role="log" aria-label="Plan discussion" aria-live="polite">
        {!(run.discussion?.length) && <p className="discussion-empty">For example: “How will the tests prove the capacity limit is safe under concurrent requests?”</p>}
        {run.discussion?.map((entry, i) => <article className={`discussion-message ${entry.role}`} key={i}><div><strong>{entry.role === "owner" ? "You" : "Planner"}</strong><span>Version {entry.version}</span></div><p>{entry.message}</p>{entry.change_summary && <p className="change-summary"><strong>Plan changes: </strong>{entry.change_summary}</p>}</article>)}
        {responding && <p role="status">Planner is responding… Implementation is paused. You can leave this page and return.</p>}
      </div>
      {(waiting || responding) && <form onSubmit={send}>
        <label htmlFor="plan-message">Your question or requested change</label>
        <textarea id="plan-message" value={message} onChange={e => setMessage(e.target.value)} maxLength={2000} disabled={busy || responding || !remaining} placeholder="Ask about the approach, tests, risks, or a decision…" aria-describedby="discussion-cost" />
        <p id="discussion-cost" className="helper">Sending uses one paid planner call. Discussion calls have a separate limit. The execution budget{run.budget ? ` of ${run.budget} calls` : ""} includes implementation, corrections, tests and reviews. An invalid implementation format may trigger one extra paid call within that budget. Sending a message requires approval of the resulting version.</p>
        {!remaining && <p className="warning">Discussion limit reached. Approve if the plan is clear and has no blockers, or cancel and start a new run with clarified requirements.</p>}
        <div className="actions"><button type="submit" disabled={busy || !online || !waiting || !remaining || !message.trim()}>Send to planner</button><small>{message.length}/2000</small></div>
      </form>}
    </div>}
    {waiting && <div className="approval">
      <h3>{questions.length ? "Resolve questions to continue" : "Ready to proceed?"}</h3>
      <p>{live ? "Approval allows implementation, tests, independent reviews, and PR publication for this plan version. GitHub review and merge remain manual." : "Approval continues this simulation. No repository changes or paid calls are made."}</p>
      {live && !run.discussion_enabled && <p>This older run does not support discussion. Start a new run to use it.</p>}
      <label className="approval-confirm"><input type="checkbox" checked={confirmed === run.plan_digest && !!run.plan_digest} onChange={e => setConfirmed(e.target.checked ? run.plan_digest : null)} disabled={busy || !!questions.length} />I have reviewed version {run.generation} and its acceptance coverage.</label>
      <button className="primary" disabled={busy || !online || !!questions.length || confirmed !== run.plan_digest || !run.plan_digest || !!message.trim()} onClick={() => act("approve_plan", {plan_digest: run.plan_digest})}>Approve this plan</button>
      {!!message.trim() ? <p className="helper">Send or clear your draft question before approving.</p> : questions.length > 0 ? <p className="helper">Resolve the open questions above before approving.</p> : confirmed !== run.plan_digest && <p className="helper">Check the review confirmation box above to enable approval.</p>}
    </div>}
  </section>;
}
