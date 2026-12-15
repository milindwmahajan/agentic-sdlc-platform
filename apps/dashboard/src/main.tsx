import {ExternalTicket,externalKey} from './ExternalTicket';
import {GettingStarted} from './GettingStarted';
import {CommandPalette} from './CommandPalette';
import {PRSummary, type LocalVerification} from './PRSummary';
import {Disclosure} from './Disclosure';
import {ProductOwner} from './ProductOwner';
import {Epics} from './Epics';
import {Analytics} from './Analytics';
import {DeliveryBoard} from './DeliveryBoard';
import {AuditExport} from './AuditExport';
import {AuthGate} from './Auth';
import {Icon} from "./Icon";
import {Select} from "./Select";
import {SystemHealth} from "./SystemHealth";
import {Repositories} from "./Repositories";
import {DiskBlocked, defaultRepository, planApprovalLabel, selectedRepository, selectRepository, type PlanApprovalMode} from "./repository";
import React, { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import "./style.css";
import {TicketIntake} from "./TicketIntake";
import {PRLifecycle, type PRStatus} from "./PRLifecycle";
import {ManualMerge} from "./ManualMerge";
import {RunRetry} from "./RunRetry";
import {Backlog} from "./Backlog";
import { MergeSettings } from "./MergeSettings";
import { PlanReview } from "./PlanReview";
import {ModelProviders} from "./ModelProviders";
import {ModelSettings, balancedPreset, qualityPreset, validSelection, type ModelCatalog} from "./ModelSettings";

type Evidence = {
  kind: string;
  status: string;
  tests: number | null;
  summary: string;
  candidate: string;
  criteria_results?: {id:string;status:string;cases:{test:string;module:string;status:string}[]}[];
  findings?: string[];
  advisories?: string[];
  criteria?: string[];
};
type Run = {
  approved_plan?:string;
  approved_revision?:number;
  backlog_item_id?:string;
  automation_state?:string;
  estimated_cost_usd?: number | null;
  recorded_cost_range_usd?: [number, number] | null;
  pending_reviews?: string[];
  stop_reason?: {code:string;label:string};
  local_verification?: LocalVerification;
  mode?: "simulation" | "live";
  repository?: string;
  pr_lifecycle?: PRStatus;
  recovery_run_id?: string;
  base?: string;
  pr?: { url: string; number: number; candidate: string } | null;
  ticket?: { provider?:string;key?:string;url: string; number: number } | null;
  plan_approval_mode?: "manual"|"auto_when_clear";
  merge_policy?: {mode:"manual"|"automatic";revision:number};
  merge_result?: {sha:string};
  task_contract?: string;
  model_config?: { roles: Record<string, {provider: string; model: string}> };
  model_usage?: { role: string; provider?: string; model: string; usage: { total_tokens?: number };
    context_manifest?: {bytes:number;limit:number;planned:string[];included:string[];trimmed:string[];near_limit:string[]} }[];
  trace?: {
    provider: string;
    trace_id: string;
    project: string;
    trace_url?: string | null;
    trace_mode: string;
  };
  id: string;
  title: string;
  requirement: string;
  criteria: string[];
  state: string;
  revision: number;
  generation: number;
  budget: number;
  spent: number;
  reserved: number;
  operations?: {outcome:string;activity:string}[];
  cycle: number;
  discussion_enabled?: boolean;
  discussion_budget?: number;
  spending?: {limit_cents:number;required_cents:number;extra_call_cents:number};
  discussion_spent?: number;
  questions?: string[];
  discussion?: {role: string; message: string; change_summary?: string; version: number; timestamp: string}[];
  plan_versions?: {version: number; plan: string[]; questions: string[]; digest: string}[];
  plan: string[] | null;
  plan_digest: string | null;
  candidate: string | null;
  evidence: Evidence[];
  verification_failures?: {code?: string; path?: string; line?: number; kind?: string; summary?: string}[];
  events: {
    sequence: number;
    state: string;
    message: string;
    timestamp: string;
  }[];
  workflow_status?: string;
};
const recoveryAdvice:Record<string,string> = {
  other_failure: "Keep this run stopped. Inspect its timeline and diagnostic reference before deciding how to proceed.",
  verification_budget: "Narrow the ticket scope or check the repository call limit before starting a new run. Both reviews are mandatory.",
  base_changed: "Start a new run from the latest base and review the updated plan before approving it.",
  test_author_schema: "Check the test agent’s output format and model configuration before retrying.",
  test_author_policy: "Review allowed test paths. The test agent must add new tests and preserve existing tests.",
  repair_rejected: "Check the repair error in the timeline and the permitted file scope before retrying.",
  implementation_schema: "Check the field errors in the timeline and the implementation model’s structured output support before retrying.",
  local_model_block: "Check the timeline for the local validation failure. Resolve it before requesting another paid run.",
  missing_runtime_change: "Check that the plan identifies the source files that implement the requested behavior. The submitted change did not modify application code.",
  missing_unit_tests: "Review the required unit tests and permitted test paths before starting a new implementation.",
  implementation_policy: "Check the rejected file or operation against the repository’s approved scope.",
  model_schema_or_policy: "Inspect the model response error and the approved file scope before retrying.",
  disk_space: "Free disk space and check System health before retrying.",
  provider_transport_error: "Check provider availability and reconcile any unconfirmed usage before another paid run.",
  sandbox_test_failure: "Review the failing tests and the last repair in the timeline before retrying.",
  lint_failure: "Inspect the reported file and lint rule under Verification failures.",
  code_review_block: "Review the findings under Verification evidence and address them in the next plan.",
  security_review_block: "Resolve security findings in Verification evidence before attempting publication.",
  policy_or_resource_gate: "Check the repository preflight and execution limits before starting another run.",
};

function stoppedReason(run: Run): string {
  const failures = run.verification_failures ?? [];
  if (run.state === "needs_attention" && failures.length &&
      (!run.stop_reason || ["sandbox_test_failure", "lint_failure"].includes(run.stop_reason.code))) {
    const names = [...new Set(failures.flatMap(failure =>
      [...(failure.summary ?? "").matchAll(/^FAILED\s+[^\s]+::([^\s]+)/gm)].map(match => match[1])
    ))];
    const cause = names.length ? names.slice(0, 3).join(", ") : failures.slice(0, 3).map(failure =>
      failure.code ? `${failure.code} at ${failure.path}:${failure.line}` : failure.kind ?? "Verification"
    ).join("; ");
    return `Stopped: ${cause} failed${run.cycle ? ` after ${run.cycle} repair attempt${run.cycle === 1 ? "" : "s"}` : ""}.`;
  }
  return run.events[run.events.length - 1]?.message || `${label(run.state)}: no further details recorded.`;
}

const label = (s: string) => s.replaceAll("_", " ");
function isSafeTraceUrl(url?: string | null): url is string {
  if (!url) return false;
  const trimmed = url.trim();
  if (!/^https:\/\/[A-Za-z0-9.-]+(?::\d+)?\/[^\s<>'"]+$/.test(trimmed)) return false;
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === "https:" && !parsed.username && !parsed.password;
  } catch {
    return false;
  }
}
async function api(path: string, body?: unknown, key?: string) {
  const r = await fetch("/v1" + path, {
    method: body ? "POST" : "GET",
    headers: body
      ? {
          "Content-Type": "application/json",
          "X-SDLC-Client": "local-demo",
          ...(key ? { "Idempotency-Key": key } : {}),
        }
      : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) {
    const e = await r.json().catch(() => ({ detail: "Service unavailable" }));
    throw new Error(
      typeof e.detail === "string"
        ? e.detail
        : "Please check the submitted fields.",
    );
  }
  return r.json();
}
function App() {
  const [createMode, setCreateMode] = useState("simulation");
  type Workspace = "product-owner" | "epics" | "analytics" | "board" | "runs" | "backlog" | "tickets" | "repositories" | "models" | "health";
  const WORKSPACES: readonly Workspace[] = ["product-owner", "epics", "analytics", "board", "runs", "backlog", "tickets", "repositories", "models", "health"];
  const workspaceFromHash = (): Workspace => {
    const raw = window.location.hash.slice(1);
    const normalized = raw === "merge" ? "repositories" : raw;
    return WORKSPACES.includes(normalized as Workspace) ? (normalized as Workspace) : "runs";
  };
  const [boardTicket,setBoardTicket]=useState<string|null>(null);
  const [focusEpicId,setFocusEpicId]=useState<string|null>(null);
  const [workspace, setWorkspace] = useState<Workspace>(workspaceFromHash);
  const showModels = workspace === "models";
  const showTickets = workspace === "tickets", showBacklog = workspace === "backlog", showOperations = workspace === "health";
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    try { return localStorage.getItem("sdlc-theme") === "dark" ? "dark" : "light"; } catch { return "light"; }
  });
  const [sidebarOpen, setSidebarOpen] = useState<boolean>(() => {
    try { return localStorage.getItem("sdlc-sidebar") !== "closed"; } catch { return true; }
  });
  const [guideDismissed, setGuideDismissed] = useState<boolean>(() => {
    try { return localStorage.getItem("sdlc-quickstart-dismissed") === "true"; } catch { return false; }
  });
  const [guideForcedOpen, setGuideForcedOpen] = useState(false);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [gateToast, setGateToast] = useState<{ id: string; title: string; state: string } | null>(null);
  const prevRunStates = useRef<Map<string, string> | null>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((open) => !open);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    try { localStorage.setItem("sdlc-sidebar", sidebarOpen ? "open" : "closed"); } catch { /* Storage optional. */ }
  }, [sidebarOpen]);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("sdlc-theme", theme); } catch { /* Theme remains usable when storage is unavailable. */ }
  }, [theme]);
  useEffect(() => {
    const onHash = () => {
      const raw = window.location.hash.slice(1);
      if (!raw) setWorkspace("runs");
      else if (raw === "merge") setWorkspace("repositories");
      else if (WORKSPACES.includes(raw as Workspace)) setWorkspace(raw as Workspace);
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  function navigate(next: Workspace) {
    if (next !== "backlog") setBoardTicket(null);
    if (next !== "epics") setFocusEpicId(null);
    setWorkspace(next);
    setShowForm(false);
    setConfirmCancel(false);
    const targetHash = next === "runs" ? "" : `#${next}`;
    if (window.location.hash !== targetHash) {
      window.history.pushState(null, "", targetHash || `${window.location.pathname}${window.location.search}`);
    }
  }
  function openEpic(id?: string) {
    setFocusEpicId(id ?? null);
    navigate("epics");
  }
  const workspaceTitle = {"product-owner":"Product Owner",epics:"Epics & Queue",analytics:"Analytics",board:"Delivery Board", runs:"Workflow runs", backlog:"Product backlog", tickets:"Ticket intake", repositories:"Repositories", models:"Model configuration", health:"System health"}[workspace];
  const workspaceSubtitle: Record<Workspace, string> = {
    "product-owner": "See the project hierarchy, resolve decisions, and accept epic outcomes.",
    epics: "Turn a product goal into dependency-ordered stories, review risks, and queue work.",
    backlog: "Draft, clarify, and approve individual tickets before handing them off to SDLC.",
    tickets: "Browse open GitHub issues, check readiness, and configure automatic planning intake.",
    board: "Track every ticket and run from backlog to manual merge across live stages.",
    runs: "From requirement to reviewed change. Inspect plans, evidence, and PR status.",
    analytics: "Measure delivery throughput, cycle times, failure root causes, and token economics.",
    repositories: "Onboard repositories, verify offline test baselines, and configure merge & approval policies.",
    models: "Assign approved providers and models for each agent role.",
    health: "Check API, PostgreSQL, Temporal, workers, sandbox, and disk status.",
  };
  const [mergeMode,setMergeMode]=useState("repository_default");
  const [planApprovalMode,setPlanApprovalMode]=useState("repository_default");
  const [manageRepoSlug,setManageRepoSlug]=useState<string|undefined>(undefined);
  const [catalog, setCatalog] = useState<ModelCatalog|null>(null);
  const [profileSelection, setProfileSelection] = useState<Record<string,string>>({});
  const [runSelection, setRunSelection] = useState<Record<string,string>>({});
  const [projectOverride,setProjectOverride]=useState("");
  const [profileRevision, setProfileRevision] = useState(0);
  const [modelMessage, setModelMessage] = useState("");
  const [modelLoading, setModelLoading] = useState(false);
  async function loadModels(forRun=false) {
    setModelLoading(true); setModelMessage("");
    try {
      const result=await api("/model-profile");
      if(!result.catalog?.options || !result.catalog?.roles) throw new Error("Model choices unavailable. Check the live runner and refresh.");
      setCatalog(result.catalog); setProfileRevision(result.revision);
      const selection=result.selection ?? result.catalog.defaults;
      setProjectOverride(result.project_override ?? "");
      setProfileSelection(result.project_override ? (result.global_selection ?? result.catalog.defaults) : selection);
      if(forRun) setRunSelection(selection);
    } catch(e) { setCatalog(null); setModelMessage((e as Error).message); }
    finally { setModelLoading(false); }
  }
  useEffect(() => {
    if (workspace === "models" && !catalog && !modelLoading) {
      void loadModels();
    }
  }, [workspace]);
  async function saveModels() {
    setBusy(true); setModelMessage("");
    try {
      const result=await api("/model-profile",{selection:profileSelection,expected_revision:profileRevision});
      setProfileRevision(result.revision); setModelMessage("Default profile saved. Existing runs and open run drafts are unchanged.");
    } catch(e) {setModelMessage((e as Error).message);}
    finally {setBusy(false);}
  }
  const [issueNumber, setIssueNumber] = useState("");
  const [liveStatus, setLiveStatus] = useState<{ready:boolean;reason:string;freeGiB?:number;checkedAt?:string;diskStatus?:string;executionLimit?:number;runBudgetCents?:number;spending?:{status:string;remaining?:number;held?:number};planApprovalMode?:PlanApprovalMode}>({
    ready: false, reason: "Checking live runner configuration…",
  });
  const usesRepositoryApproval = Boolean(issueNumber) || planApprovalMode === "repository_default";
  const effectivePlanApproval = usesRepositoryApproval
    ? liveStatus.planApprovalMode
    : planApprovalMode === "auto_when_clear" ? "auto_when_clear" : "manual";
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("all");
  const [runModeFilter, setRunModeFilter] = useState<"all" | "live" | "simulation">("all");
  const [runLimit, setRunLimit] = useState(25);
  const [runs, setRuns] = useState<Run[]>([]),
    [selected, setSelected] = useState<string | null>(()=>sessionStorage.getItem('sdlc.lastRun.'+selectedRepository())),
    [run, setRun] = useState<Run | null>(null);
  const [error, setError] = useState(""),
    [busy, setBusy] = useState(false),
    [connection, setConnection] = useState<"checking" | "online" | "offline">("checking"),
    [updated, setUpdated] = useState("");
  const online = connection === "online";
  function openOwnerTarget(t:{target:'epic'|'ticket'|'run';id:string;repository:string}) {
    if(t.repository!==selectedRepository()) {
      selectRepository(t.repository,()=>{
        sessionStorage.setItem('sdlc.owner-target',JSON.stringify(t));
        window.location.hash=t.target==='epic'?'epics':t.target==='ticket'?'backlog':'runs';
      });
      return;
    }
    if(t.target==='epic')openEpic(t.id);
    else if(t.target==='ticket'){setBoardTicket(t.id);navigate('backlog');}
    else {setSelected(t.id);setRun(null);navigate('runs');}
  }
  useEffect(()=>{
    const raw=sessionStorage.getItem('sdlc.owner-target');
    if(raw){sessionStorage.removeItem('sdlc.owner-target');try{const t=JSON.parse(raw);if(t.repository===selectedRepository()&&typeof t.id==='string'&&['epic','ticket','run'].includes(t.target))openOwnerTarget(t);}catch{/* Ignore an obsolete navigation hint. */}}
  },[]);

  const connectionLabel = connection === "checking" ? "Connecting to services…" : "Connection unavailable";
  const connectionColor = connection === "checking" ? "" : online ? "green" : "orange";
  const [showForm, setShowForm] = useState(false),
    [revise, setRevise] = useState(false),
    [draft, setDraft] = useState(""),
    [criteriaDraft, setCriteriaDraft] = useState("");
  const [title, setTitle] = useState("Validate retry configuration"),
    [requirement, setRequirement] = useState(
      "Reject invalid retry settings before invoking the operation, while preserving valid defaults.",
    );
  const [criteria, setCriteria] = useState(
    "Reject negative retry counts before calling the operation\nPreserve successful execution for valid settings\nExisting unit and regression tests must pass",
  );
  const [scenario, setScenario] = useState("repair"),
    [budget, setBudget] = useState(20);
  // Keep create idempotency stable across an ambiguous network failure.
  const [pendingCreate, setPendingCreate] = useState<{
    key: string;
    payload: string;
  } | null>(null);
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const [list, , live] = await Promise.all([api("/runs"), api("/health"), api("/live/status").catch(() => ({ ready: false, reason: "Live runner unavailable" }))]);
        if (!stopped) setLiveStatus({
          ready: live.ready === true,
          diskStatus: live.disk_status,
          checkedAt: new Date().toLocaleTimeString(),
          freeGiB: [live.host_disk?.free_bytes,live.runtime_disk?.free_bytes].filter(Number.isFinite)
            .map(n=>n/2**30).sort((a,b)=>a-b)[0],
          executionLimit: live.execution_limit,
          runBudgetCents: live.run_budget_cents,
          spending: live.spending,
          reason: live.reason || (live.ready ? "Live runner configured" : "Live execution is not configured"),
          planApprovalMode: live.plan_approval_mode === "auto_when_clear" || live.plan_approval_mode === "manual"
            ? live.plan_approval_mode : undefined,
        });
        if (stopped) return;
        const nextStates = new Map<string, string>(list.map((item: Run) => [item.id, item.state]));
        if (prevRunStates.current !== null) {
          const newlyWaiting = list.find(
            (item: Run) =>
              ["awaiting_plan_approval", "awaiting_review_retry", "ready_for_review"].includes(item.state) &&
              prevRunStates.current!.get(item.id) !== item.state,
          );
          if (newlyWaiting) {
            setGateToast({ id: newlyWaiting.id, title: newlyWaiting.title, state: newlyWaiting.state });
          }
        }
        prevRunStates.current = nextStates;
        setRuns(list);
        setConnection("online");
        setUpdated(new Date().toLocaleTimeString());
        if (!selected && list.length) setSelected(list[0].id);
        if(selected)sessionStorage.setItem('sdlc.lastRun.'+selectedRepository(),selected);
        if (selected) {
          try {
            const current = await api("/runs/" + encodeURIComponent(selected));
            if (!stopped) setRun(current);
          } catch {
            const fallback = list.find((item: Run) => item.id === selected) ?? null;
            if (!stopped) {
              setRun(fallback);
              if(!fallback && list.length)setSelected(list[0].id);
            }
          }
        }
      } catch {
        if (!stopped) setConnection("offline");
      } finally {
        if (!stopped) timer = setTimeout(poll, 1500);
      }
    };
    poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [selected]);
  async function create(e: React.FormEvent) {
    e.preventDefault();
    if(createMode === "live" && !issueNumber && !validSelection(catalog,runSelection)) {setError("Choose approved models for every role before starting.");return;}
    setBusy(true);
    setError("");
    const requirementFields = {
      title,
      requirement,
      criteria: criteria.split("\n").map(x => x.trim()).filter(Boolean),
    };
    const approvalFields = usesRepositoryApproval
      ? {expected_plan_approval_mode: effectivePlanApproval}
      : {plan_approval_mode: effectivePlanApproval};
    const body = createMode === "simulation"
      ? {...requirementFields, scenario, budget}
      : issueNumber
        ? {issue_number: Number(issueNumber), ...approvalFields}
        : {...requirementFields, issue_number: null, model_selection: runSelection, merge_mode: mergeMode, ...approvalFields};
    const payload = JSON.stringify({ mode: createMode, ...body });
    const key =
      pendingCreate?.payload === payload
        ? pendingCreate.key
        : crypto.randomUUID();
    setPendingCreate({ key, payload });
    try {
      const r = await api(createMode === "live" ? "/live/runs" : "/runs", body, key);
      setSelected(r.id);
      setRun(null);
      setShowForm(false);
      if (createMode === "simulation" && !guideDismissed) dismissGuide();
      setPendingCreate(null);
      setSearch("");
      setFilter("all");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const pendingCommand = useRef<{payload: string; key: string} | null>(null);
  async function act(action: string, extra: Record<string, unknown> = {}) {
    if (!run) return false;
    setBusy(true);
    setError("");
    try {
      const body = { expected_revision: run.revision, action, ...extra };
      const payload = JSON.stringify({runId: run.id, ...body});
      const key = pendingCommand.current?.payload === payload ? pendingCommand.current.key : crypto.randomUUID();
      pendingCommand.current = {payload, key};
      await api("/runs/" + run.id + "/commands", {command_id: key, ...body});
      pendingCommand.current = null;
      const current = await api("/runs/" + run.id);
      setRun(current);
      setRuns((old) =>
        old.map((item) => (item.id === current.id ? current : item)),
      );
      setRevise(false);
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }
  function openRun(id:string) {
    setSelected(id);
    setRun(current=>current?.id===id ? current : runs.find(entry=>entry.id===id)??null);
    navigate("runs");
    requestAnimationFrame(()=>document.getElementById("run-progress")?.focus());
  }
  const firstEvent=run?.events[0];
  const lastEvent=run?.events.at(-1);
  const elapsedSeconds=firstEvent && lastEvent
    ? Math.round((Date.parse(lastEvent.timestamp)-Date.parse(firstEvent.timestamp))/1000)
    : 0;
  const isLive = run?.mode === "live";
  const approvalLabel = run?.plan_approval_mode === "auto_when_clear" ? "Clear plans may be auto-approved" : run?.plan_approval_mode === "manual" || run?.mode === "simulation" ? "Human plan approval required" : "Plan approval follows the run policy";
  const closed = (r: Run) => ["cancelled", "reviewed", "expired", "pr_opened", "pr_open_clean", "pr_behind_base", "pr_conflicted", "pr_merged", "pr_closed_unmerged", "pr_status_pending", "merged", "merge_unconfirmed"].includes(r.state) || (r.mode === "live" && r.state === "needs_attention");
  const terminal =
    run && closed(run);
  const active = runs.filter(
    (r) => !closed(r),
  ).length;
  const needsHuman = (r: Run) => ["awaiting_plan_approval", "awaiting_review_retry", "ready_for_review", "needs_attention", "merge_unconfirmed"].includes(r.state);
  const awaitingHumanCount = runs.filter((r) => ["awaiting_plan_approval", "awaiting_review_retry", "ready_for_review"].includes(r.state)).length;
  useEffect(() => {
    document.title = awaitingHumanCount > 0 ? `(${awaitingHumanCount}) SDLC Studio · Local workspace` : "SDLC Studio · Local workspace";
  }, [awaitingHumanCount]);
  const filteredRuns = runs.filter((r) =>
    (r.title + " " + r.requirement).toLowerCase().includes(search.toLowerCase()) &&
    (runModeFilter === "all" || (runModeFilter === "live" ? r.mode === "live" : r.mode !== "live")) &&
    (filter === "all" || (filter === "active" ? !closed(r) : filter === "attention" ? needsHuman(r) : closed(r))),
  );
  useEffect(() => { setRunLimit(25); }, [search, filter, runModeFilter]);
  const journeyComplete = !!run && ["reviewed", "merged", "pr_merged"].includes(run.state);
  const stages = ["Requirement", "Plan approval", "Implement", "Verification", "Review & merge"];
  const stage = !run ? 0 : run.state === "planning" ? 0 : ["awaiting_plan_approval", "discussing_plan"].includes(run.state) ? 1 : ["implementing", "repairing"].includes(run.state) ? 2 : ["ready_for_review", "reviewed", "pr_opened", "pr_open_clean", "pr_behind_base", "pr_conflicted", "pr_merged", "pr_closed_unmerged", "pr_status_pending", "awaiting_checks", "merging", "merged", "merge_unconfirmed"].includes(run.state) ? 4 : 3;
  const isWorkflowWorkspace = ["epics", "backlog", "tickets", "board", "runs", "analytics"].includes(workspace);
  const activeJourneyIndex = workspace === "epics" ? 0 : workspace === "backlog" || workspace === "tickets" ? 1 : workspace === "analytics" ? 5 : workspace === "board" ? 3 : stage <= 1 ? 2 : stage <= 3 ? 3 : 4;
  const showGuide = workspace === "runs" && !showForm && (guideForcedOpen || !guideDismissed);
  const simulationIsPrimary = showGuide || !liveStatus.ready || (showForm && createMode === "simulation");
  const focusQuickStart = useRef(false);
  useEffect(() => {
    if (showGuide && focusQuickStart.current) {
      document.getElementById("quick-start-guide")?.focus();
      focusQuickStart.current = false;
    }
  }, [showGuide]);
  function openQuickStart() {
    const guide = document.getElementById("quick-start-guide");
    if (guide) {
      guide.focus();
      return;
    }
    focusQuickStart.current = true;
    setGuideForcedOpen(true);
    navigate("runs");
  }
  function dismissGuide() {
    setGuideForcedOpen(false);
    setGuideDismissed(true);
    try { localStorage.setItem("sdlc-quickstart-dismissed", "true"); } catch { /* Storage optional. */ }
  }
  function openSimulationForm() {
    navigate("runs");
    setCreateMode("simulation");
    setTitle("Validate retry configuration");
    setRequirement("Reject invalid retry settings before invoking the operation, while preserving valid defaults.");
    setCriteria("Reject negative retry counts before calling the operation\nPreserve successful execution for valid settings\nExisting unit and regression tests must pass");
    setShowForm(true);
  }
  function fillPilotExample() {
    setTitle("Create a task");
    setRequirement("Add POST /tasks to the task tracker pilot with a validated title and an in-memory task store. No authentication, database, or deployment changes.");
    setCriteria("Accept exactly one string title, trim outer whitespace, preserve internal whitespace, and require 1–120 Unicode code points\nReturn HTTP 201 with a unique UUID id, normalized title, and status todo; duplicate titles are allowed and each request creates a distinct task\nReject missing, null, non-string, blank, over-limit titles and unknown fields with HTTP 422 without creating tasks; validate input before checking capacity\nNo Location header is required, and JSON field order is not part of the response contract\nUse single-process in-memory storage isolated per test; document that restarting loses all tasks\nAllow at most 1,000 stored tasks per application instance: a valid request at capacity returns HTTP 503 without creating or replacing a task; concurrent requests must not exceed the limit\nPreserve all existing health checks; add success, invalid-input, Unicode boundary, duplicate-title, storage-isolation, capacity-boundary, and no-mutation-on-rejection tests\nDocument the request, response, validation and capacity errors in OpenAPI and add a README request example and the in-memory limitations");
  }
  function openLiveForm() {
    navigate("runs");
    void loadModels(true);
    setCreateMode("live");
    setShowForm(true);
    if (selectedRepository() === defaultRepository) {
      fillPilotExample();
    } else {
      setTitle("");
      setRequirement("");
      setCriteria("");
    }
  }
  return (
    <DiskBlocked.Provider value={liveStatus.diskStatus === "blocked" || (workspace === "epics" && (!online || !liveStatus.ready))}>
    <div className={"shell" + (sidebarOpen ? "" : " sidebar-collapsed")}>
      <aside id="app-sidebar" hidden={!sidebarOpen}>
        <a className="brand" href="/">
          <img className="brand-mark" src="/brand/sdlc-mark.svg" alt="" width="34" height="34" />
          <span>
            SDLC<span className="brand-light"> Studio</span>
          </span>
        </a>
        <div className="workspace">
          <span className="avatar"><Icon name="workspace" /></span>
          <div>
            Local workspace<small>Single-owner control plane</small>
          </div>
        </div>
        <nav className="workspace-nav" aria-label="Main navigation">
          <span className="nav-group">PLAN &amp; INTAKE</span>
          <button className={"nav " + (workspace === "product-owner" ? "active" : "")} aria-current={workspace === "product-owner" ? "page" : undefined} onClick={()=>navigate("product-owner")}><Icon name="epics" />Product Owner</button>
          <button className={"nav " + (workspace === "epics" ? "active" : "")} aria-current={workspace === "epics" ? "page" : undefined} onClick={()=>navigate("epics")}><Icon name="epics" />Epics & Queue</button>
          <button className={"nav " + (showBacklog ? "active" : "")} aria-current={showBacklog ? "page" : undefined} onClick={()=>navigate("backlog")}><Icon name="backlog" />Backlog</button>
          <button className={"nav " + (showTickets ? "active" : "")} aria-current={showTickets ? "page" : undefined} onClick={()=>navigate("tickets")}><Icon name="ticket" />Ticket intake</button>
          <span className="nav-group">EXECUTE &amp; OBSERVE</span>
          <button className={"nav " + (workspace === "board" ? "active" : "")} aria-current={workspace === "board" ? "page" : undefined} onClick={()=>navigate("board")}><Icon name="board" />Delivery Board</button>
          <button className={"nav " + (workspace === "runs" ? "active" : "")} aria-current={workspace === "runs" ? "page" : undefined} onClick={()=>navigate("runs")}><Icon name="workflow" />Workflow runs {awaitingHumanCount > 0 && <span className="nav-attention" title={`${awaitingHumanCount} awaiting human decision`}>{awaitingHumanCount}</span>}{active > 0 && <span>{active}</span>}</button>
          <button className={"nav " + (workspace === "analytics" ? "active" : "")} aria-current={workspace === "analytics" ? "page" : undefined} onClick={()=>navigate("analytics")}><Icon name="analytics" />Analytics</button>
          <span className="nav-group">PLATFORM &amp; GOVERNANCE</span>
          <button className={"nav " + (workspace === "repositories" ? "active" : "")} aria-current={workspace === "repositories" ? "page" : undefined} onClick={()=>{setManageRepoSlug(undefined);navigate("repositories");}}><Icon name="repository" />Repositories</button>
          <button className={"nav " + (showModels ? "active" : "")} aria-current={showModels ? "page" : undefined} onClick={()=>{navigate("models");void loadModels();}}><Icon name="models" />Model configuration</button>
          <button className={"nav " + (showOperations ? "active" : "")} aria-current={showOperations ? "page" : undefined} onClick={()=>navigate("health")}><Icon name="health" />System health <span className={"dot " + connectionColor} /></button>
        </nav>
        <div className="aside-bottom">
          <button type="button" className="nav aside-guide-btn" onClick={() => setPaletteOpen(true)}>
            <Icon name="search" />
            Quick jump <kbd>⌘K</kbd>
          </button>
          <span className={"dot " + connectionColor} />
          {online ? "Local services online" : connectionLabel}
          <small>PostgreSQL · Temporal</small>
        </div>
      </aside>
      <main className={workspace === "board" ? "wide-workspace" : undefined}>
        <div className="topbar">
          <button
            type="button"
            className="sidebar-toggle"
            aria-controls="app-sidebar"
            aria-expanded={sidebarOpen}
            aria-label={sidebarOpen ? "Hide left menu" : "Show left menu"}
            title={sidebarOpen ? "Hide left menu" : "Show left menu"}
            onClick={() => setSidebarOpen((open) => !open)}
          >
            <Icon name="sidebar" />
            <span>{sidebarOpen ? "Hide menu" : "Show menu"}</span>
          </button>
          <span className="location">Workspace <span className="breadcrumb">/</span> {workspaceTitle}</span>
          <Repositories mode="compact" onManage={()=>{setManageRepoSlug(selectedRepository());navigate("repositories");}} />
          <button type="button" className="connection" title={`${liveStatus.reason} — Open System health`} onClick={()=>navigate("health")}><span className={"dot " + connectionColor} />{online ? (liveStatus.diskStatus === "blocked" ? "Live runs blocked" : liveStatus.ready ? "Live runner ready" : "Services connected") : connectionLabel}</button>
          <button type="button" className="quick-start-trigger" aria-label="Quick start guide" onClick={openQuickStart}><Icon name="help" />Quick start</button>
          <button className="theme-toggle" aria-label={theme === "light" ? "Switch to dark theme" : "Switch to light theme"} onClick={()=>setTheme(theme === "light" ? "dark" : "light")}><Icon name={theme === "light" ? "moon" : "sun"} />{theme === "light" ? "Dark" : "Light"}</button>
        </div>
        <header>
          <div>
            <span className="eyebrow">DEVELOPMENT CONTROL PLANE</span>
            <h1>{workspaceTitle}</h1>
            <p>{workspaceSubtitle[workspace]}</p>
          </div>
          <div className="actions">{workspace !== "runs" && <button onClick={()=>navigate("runs")}>Back to Runs</button>}{["runs","board","backlog","tickets","epics"].includes(workspace) && <><button disabled={liveStatus.diskStatus === "blocked"} className={workspace === "runs" && !simulationIsPrimary ? "primary" : undefined} onClick={openLiveForm}>+ Live pilot run</button><button className={workspace === "runs" && simulationIsPrimary ? "primary" : undefined} onClick={() => { if (showForm && createMode === "simulation") { setShowForm(false); } else { openSimulationForm(); } }}>
            {showForm && createMode === "simulation" ? "Close form" : "+ Free simulation"}
          </button></>}</div>
        </header>
        {online && ["blocked","warning"].includes(liveStatus.diskStatus ?? "") &&
          <div className="notice next-action" role="status">
            <strong>{liveStatus.diskStatus === "blocked" ? "Live runs blocked" : "Low disk space"}</strong>
            <span>{liveStatus.diskStatus === "blocked" ? liveStatus.reason : "Less than 5 GiB free. Builds and paid calls stop below 2 GiB."}</span>
            {workspace !== "health" && <button onClick={()=>navigate("health")}>Check disk space</button>}
          </div>}
        {["runs","epics","health"].includes(workspace) && liveStatus.checkedAt && <p className="helper" aria-label="Paid work readiness">
          {online && liveStatus.ready && liveStatus.diskStatus!=="blocked" ? "Runner configured" : "Paid work unavailable"}
          {" · "}{liveStatus.freeGiB===undefined?"Free space unknown":Math.floor(liveStatus.freeGiB*100)/100+" GiB free"} · 2 GiB minimum · Status read {liveStatus.checkedAt}
          {online && liveStatus.spending?.status==="off" && " · No shared spending limit"}
          {online && liveStatus.spending?.remaining!==undefined && ` · Studio budget $${(Math.floor(liveStatus.spending.remaining/10000)/100).toFixed(2)} available · $${(Math.ceil((liveStatus.spending.held||0)/10000)/100).toFixed(2)} reserved`}
          {!online?" · Offline, status may be stale":!liveStatus.ready && workspace==="epics" && liveStatus.diskStatus!=="blocked"?" · "+liveStatus.reason:""}
        </p>}
        {showGuide && (
          <GettingStarted
            liveReady={liveStatus.ready}
            liveReason={liveStatus.reason}
            activeRepo={selectedRepository()}
            approvalMode={liveStatus.planApprovalMode}
            onStartSimulation={openSimulationForm}
            onOpenWorkspace={(target) => navigate(target)}
            onDismiss={dismissGuide}
          />
        )}
        {isWorkflowWorkspace && <nav className="journey-strip" aria-label="SDLC journey">{([
          ["epics","Product Goal / Epic","Define a product goal, break it into stories, and review risks"],
          ["backlog","Backlog & Queue","Clarify and approve individual tickets before execution"],
          ["runs","Plan Approval","Review the generated plan and answer planner questions"],
          ["board","Isolated Build & Verify","Monitor isolated development, test authoring, and reviews"],
          ["board","PR & Manual Merge","Inspect PR checks and complete manual merge in GitHub"],
          ["analytics","Analytics","Review delivery throughput, wait times, and token usage"]
        ] as const).map(([target,label,hint],i)=><button key={label} title={hint} className={i === activeJourneyIndex ? "active" : undefined} aria-current={i === activeJourneyIndex ? "step" : undefined} onClick={()=>navigate(target)}><span>{i+1}</span>{label}</button>)}</nav>}
        {workspace === "runs" && <div className="notice">
          <strong>{isLive ? "LIVE RUN SELECTED" : "SIMULATION MODE"}</strong>
          <span>
            {isLive ? `Paid agents · ${approvalLabel} · Manual merge in GitHub.` : "Fixture agents · No model charges or repository changes."}
          </span>
        </div>}

        {connection === "offline" && (
          <div className="warning" role="status">
            Service connection unavailable. Displayed data may be stale. Actions
            are disabled.
          </div>
        )}
        {error && (
          <div className="error" role="alert">
            {error}
            <button onClick={() => setError("")}>Dismiss</button>
          </div>
        )}
        {workspace === "product-owner" && <ProductOwner onOpen={openOwnerTarget}/>}
        {workspace === "analytics" && <Analytics onOpenRun={(id,repository)=>repository && repository!==selectedRepository()?openOwnerTarget({target:"run",repository,id}):openRun(id)}/>}
        {workspace === "board" && <DeliveryBoard runs={runs} online={online} connecting={connection === "checking"} onOpenRun={openRun} onBacklog={id=>{setBoardTicket(id);navigate("backlog");}} onEpics={openEpic} onSimulation={()=>{setWorkspace("runs");setCreateMode("simulation");setShowForm(true);}}/>}
        {workspace === "repositories" && <div className="repo-governance-layout"><Repositories mode="workspace" initialSlug={manageRepoSlug} /><MergeSettings request={api}/></div>}
        {showModels && <section className="panel model-profile" aria-label="Model configuration">
          <div className="section-title"><h2>Default model profile</h2><button disabled={busy||modelLoading} onClick={()=>void loadModels()}>Reload profile</button></div>
          {projectOverride && <p className="status-banner">This page edits global defaults. {projectOverride} uses its own agent models. Manage those in Repositories.</p>}
          <p>Choose the provider and model for each agent. These defaults apply to future runs; every run keeps its own approved selection.</p>
          <p>Only operator-approved choices are listed. API keys stay in local secret storage. Missing provider keys disable their choices. No automatic provider fallback.</p>
          {modelLoading ? <p role="status">Loading model choices…</p> : catalog && <>
            <div className="actions">
              <button type="button" disabled={busy} onClick={()=>setProfileSelection(balancedPreset(catalog))}>Preset: Balanced (fast planner + frontier coder)</button>
              <button type="button" disabled={busy} onClick={()=>setProfileSelection(qualityPreset(catalog))}>Preset: Maximum Quality</button>
              <button type="button" disabled={busy} onClick={()=>setProfileSelection(catalog.defaults)}>Use operator defaults</button>
            </div>
            <ModelSettings catalog={catalog} selection={profileSelection} onChange={setProfileSelection} disabled={busy} />
          </>}
          {modelMessage && <p className="notice status-banner" role="status">{modelMessage}</p>}
          <div className="actions"><button className="primary" disabled={busy||modelLoading||!validSelection(catalog,profileSelection)} onClick={()=>void saveModels()}>Save default profile</button></div>
          <p className="helper">The catalog defines supported request settings. Provider access and inference compatibility are checked by the runner; selection alone is not a successful provider test.</p>
          {catalog && <ModelProviders catalog={catalog} disabled={busy} onRefresh={() => loadModels()} onMessage={setModelMessage} />}
        </section>}
        {showOperations && <SystemHealth/>}
        <Epics active={workspace === "epics"} runs={runs} initialEpicId={focusEpicId} onOpenRun={openRun} onBacklog={id=>{setBoardTicket(id);navigate("backlog");}}/>
        {showBacklog && <Backlog initialItemId={boardTicket} onOpenRun={openRun} onEpics={openEpic}/>}
        {showTickets && <TicketIntake onStarted={()=>{}} onOpenRun={openRun}/>}
        {showForm && (
          <form className="panel form" onSubmit={create}>
            <div className="section-title">
              <h2>{createMode === "live" ? "Start a live pilot requirement" : "Start a simulated requirement"}</h2>
              <span>{createMode === "live" ? `${selectedRepository()} · ${liveStatus.executionLimit ? "up to " + liveStatus.executionLimit + " execution calls" : "repository execution limit"}${liveStatus.runBudgetCents ? " · $"+(liveStatus.runBudgetCents/100).toFixed(2)+" estimated limit including discussions" : " + 3 optional discussion calls"}` : "No credentials needed"}</span>
            </div>
            {createMode === "live" && <>{!liveStatus.ready && <p className="warning">{liveStatus.reason}</p>}<div className="actions"><button type="button" onClick={()=>navigate("tickets")}>Browse tickets and check readiness</button><button type="button" onClick={fillPilotExample}>Fill pilot example</button><button type="button" onClick={()=>{setTitle("");setRequirement("");setCriteria("");}}>Clear fields</button></div><p>One invalid implementation format may trigger an extra paid call within the run limit. Source and ticket content will be sent to the configured model provider(s). The plan approval policy below controls when implementation can start. GitHub checks and the approved merge policy are required before merging.</p><label>GitHub issue number (optional)<input type="number" min={1} value={issueNumber} onChange={e => setIssueNumber(e.target.value)} placeholder="Leave blank to use the requirement below" /></label><p>An issue uses its own structured requirement and acceptance criteria, saved model defaults, and manual merge. Use the ticket picker to preview readiness. Leave the issue number blank to enter a standalone requirement.</p></>}
            {createMode === "live" && !issueNumber && <label>Plan approval for this run<Select aria-label="Plan approval for this run" value={planApprovalMode} onChange={e=>setPlanApprovalMode(e.target.value)} disabled={busy}>
              <option value="repository_default">Use repository policy</option>
              <option value="manual">Require manual plan approval for this run</option>
              <option value="auto_when_clear">Auto-approve clear plan (0 blocking questions)</option>
            </Select><small>When auto-approval is enabled, blocking questions still require a human decision. Sandbox checks and reviews still apply.</small></label>}
            {createMode === "live" && !issueNumber && <label>Merge behavior for this run<Select aria-label="Merge behavior for this run" value={mergeMode} onChange={e=>setMergeMode(e.target.value)} disabled={busy}>
              <option value="repository_default">Use repository policy (shown in plan approval)</option>
              <option value="manual">Require human review and manual merge for this run</option>
            </Select><small>Automatic merging is possible only when enabled for this repository and explicitly included in the plan you approve.</small></label>}
            {createMode === "live" && !issueNumber && <div className="run-models"><h3>Models for this run</h3><p>Change any role for this run only. The selection is recorded before planning and bound to plan approval. Starting can incur provider charges.</p>
              {modelLoading ? <p role="status">Loading model choices…</p> : catalog && <ModelSettings catalog={catalog} selection={runSelection} onChange={setRunSelection} disabled={busy} />}
              {modelMessage && <p role="status">{modelMessage}</p>}
              <button type="button" disabled={busy||modelLoading} onClick={()=>void loadModels(true)}>Reload saved model profile</button>
            </div>}
            {(createMode === "simulation" || !issueNumber) && <>
            <label>
              Title
              <input
                required
                minLength={3}
                maxLength={120}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
              />
            </label>
            <label>
              Business requirement
              <textarea
                required
                minLength={10}
                maxLength={4000}
                value={requirement}
                onChange={(e) => setRequirement(e.target.value)}
              />
            </label>
            <label>
              Acceptance criteria <small>One per line</small>
              <textarea
                required
                value={criteria}
                onChange={(e) => setCriteria(e.target.value)}
              />
            </label>
            </>}
            {createMode === "simulation" && <div className="form-row">
              <label>
                Scenario
                <Select
                  value={scenario}
                  onChange={(e) => setScenario(e.target.value)}
                >
                  <option value="success">Successful verification</option>
                  <option value="repair">Regression → repair → recheck</option>
                  <option value="blocked">Blocking security finding</option>
                  <option value="empty_tests">
                    Empty test suite rejection
                  </option>
                </Select>
              </label>
              <label>
                Simulation budget (units)
                <input
                  type="number"
                  min={1}
                  max={100}
                  value={budget}
                  onChange={(e) => setBudget(Number(e.target.value))}
                />
              </label>
            </div>}
            {createMode === "live" && <p className="notice">
              <strong>{usesRepositoryApproval ? "Repository approval policy" : "Approval policy for this run"}</strong>
              <span>{planApprovalLabel(effectivePlanApproval)} Starting this run can incur model charges.</span>
            </p>}
            <button className="primary" disabled={busy || !online || (createMode === "live" && (!liveStatus.ready || (!issueNumber && (modelLoading || !validSelection(catalog,runSelection)))))}>
              {busy ? "Submitting…" : createMode === "live" ? "Create live run" : "Create simulation"}
            </button>
          </form>
        )}
        {workspace === "runs" && <>
        <div className="metrics">
          <button type="button" className={"metric-card" + (filter === "all" ? " active" : "")} aria-pressed={filter === "all"} onClick={() => setFilter("all")}>
            <small>RECENT RUNS</small>
            <strong>{runs.length}</strong>
            <span className="metric-note">{runs.length ? `Latest ${runs.length} loaded` : "No runs loaded"}</span>
          </button>
          <button type="button" className={"metric-card" + (filter === "active" ? " active" : "")} aria-pressed={filter === "active"} onClick={() => setFilter("active")}>
            <small>OPEN WORK</small>
            <strong>{active}</strong>
            <span className="metric-note">In progress or awaiting a decision</span>
          </button>
          <button type="button" className={"metric-card" + (awaitingHumanCount > 0 ? " metric-attention" : "") + (filter === "attention" ? " active" : "")} aria-pressed={filter === "attention"} onClick={() => setFilter("attention")}>
            <small>AWAITING HUMAN</small>
            <strong>{awaitingHumanCount}</strong>
            <span className="metric-note">Plan and final review approvals</span>
          </button>
          <button type="button" className={"metric-card" + (filter === "closed" ? " active" : "")} aria-pressed={filter === "closed"} onClick={() => setFilter("closed")}>
            <small>REAL MERGES</small>
            <strong>{new Set(runs.filter(r=>r.mode==="live"&&["merged","pr_merged"].includes(r.state)).map(r=>r.pr?.url||r.id)).size}</strong>
            <span className="metric-note">Platform-confirmed in loaded history</span>
          </button>
        </div>
        <div className="workbench">
          <section className="run-list panel">
            <div className="section-title">
              <h2>Runs</h2>
              <span>Latest first</span>
            </div>
            <div className="run-tools">
              <input type="search" aria-label="Search runs" placeholder="Search requirements…" value={search} onChange={(e) => setSearch(e.target.value)} />
              <div className="filters" aria-label="Filter runs">
                {[["all", "All runs"], ["active", "Open"], ["attention", "Needs attention"], ["closed", "Closed"]].map(([value, title]) => <button key={value} aria-pressed={filter === value} onClick={() => setFilter(value)}>{title}</button>)}
              </div>
              <div className="filters" aria-label="Filter run mode">
                {([["all", "All modes"], ["live", "Live"], ["simulation", "Simulated"]] as const).map(([value, title]) => <button key={value} aria-pressed={runModeFilter === value} onClick={() => setRunModeFilter(value)}>{title}</button>)}
              </div>
            </div>
            {runs.length === 0 ? (
              <div className="empty">
                <h3>Your first workflow starts here.</h3>
                <p>
                  Create a simulation to inspect planning, approvals,
                  verification, and recovery.
                </p>
                <div className="actions empty-actions">
                  <button type="button" className="primary" onClick={openSimulationForm}>Start simulation</button>
                  <button type="button" onClick={() => navigate("epics")}>Create an epic</button>
                </div>
              </div>
            ) : (
              filteredRuns.length === 0 ? <div className="empty"><h3>No matching runs</h3><p>Try another search or filter.</p><button onClick={() => { setSearch(""); setFilter("all"); }}>Clear filters</button></div> : <>
                {filteredRuns.slice(0, runLimit).map((r) => (
                <button
                  className={
                    "run-item " + (selected === r.id ? "selected" : "")
                  }
                  key={r.id}
                  aria-current={selected === r.id ? "true" : undefined}
                  onClick={() => {
                    setSelected(r.id);
                    setRun(null);
                    setRevise(false);
                    setConfirmCancel(false);
                  }}
                >
                  <span className={"status-dot " + r.state} />
                  <div>
                    <strong>{r.title}</strong>{externalKey(r.ticket)&&<small>{externalKey(r.ticket)}</small>}
                    <span>{label(r.state)}</span>
                    <small>
                      {r.mode === "live" ? "LIVE" : "SIMULATION"} · Revision {r.revision} · generation {r.generation}
                    </small>
                  </div>
                  <span className="chevron">›</span>
                </button>
              ))}
              {filteredRuns.length > runLimit && <button type="button" className="board-col-more" onClick={() => setRunLimit((n) => n + 25)}>Show more runs ({filteredRuns.length - runLimit} remaining)</button>}
              </>
            )}
          </section>
          <section className="detail">
            {!run ? (
              <div className="panel empty">
                <div className="large-icon"><Icon name="workflow" /></div>
                <h2>
                  {selected
                    ? "Loading workflow…"
                    : "Select a run to see its story"}
                </h2>
                <p>Plans, decisions, and evidence appear here.</p>
                {!selected && (
                  <div className="actions empty-actions">
                    <button type="button" className="primary" onClick={openSimulationForm}>Start simulation</button>
                  </div>
                )}
              </div>
            ) : (
              <>
                <div id="run-progress" tabIndex={-1} className="journey panel">
                  <div className="section-title"><h2>Workflow progress</h2><span>Generation {run.generation}</span></div>
                  {isLive && lastEvent && <p className="helper">
                    {label(run.automation_state || run.state)} · {lastEvent.message}
                    {elapsedSeconds>0 && <span> · {elapsedSeconds}s through latest event</span>}
                  </p>}
                  {run.automation_state ? <p role="status">Delivered through a verified GitHub merge. The automated workflow stopped before publication.</p> : ["cancelled", "expired", "needs_attention"].includes(run.state) ? <p className="journey-paused">{stoppedReason(run)}</p> :
                  <ol className="stages" aria-label="Workflow progress">{stages.map((name, i) => <li key={name} className={i < stage || journeyComplete ? "done" : i === stage ? "current" : ""} aria-current={i === stage && !journeyComplete ? "step" : undefined}><span>{i < stage || journeyComplete ? "✓" : String(i + 1).padStart(2, "0")}</span><strong>{name}</strong></li>)}</ol>}
                </div>
                {isLive && run.backlog_item_id && <div className="notice next-action">
                  <strong>BL-{run.backlog_item_id.slice(0,8)} · revision {run.approved_revision}</strong>
                  {["pr_merged","merged"].includes(run.state) ? <>
                    <span>Owner review · Check success criteria before accepting the epic.</span>
                    <button type="button" onClick={()=>navigate("product-owner")}>Review delivery</button>
                  </> : <>
                    <span>Review the approved scope and dependencies.</span>
                    <button type="button" onClick={()=>{setBoardTicket(run.backlog_item_id!);navigate("backlog");}}>View source ticket</button>
                  </>}
                </div>}
                {isLive && run.state==="needs_attention" && <p className="helper">
                  {run.pr ? "PR recorded." : run.operations?.some(op=>op.activity==="live_publish") ? "Publication attempted. Confirm the result on GitHub." : "No PR recorded in Studio."}
                  {" "}{run.spent} execution calls recorded · {run.reserved} unconfirmed. A new run requires separate authorization.
                </p>}
                {run.state==="needs_attention" && run.stop_reason && recoveryAdvice[run.stop_reason.code] &&
                  <div className="notice next-action">
                    <strong>{run.stop_reason.label}</strong>
                    <span>{recoveryAdvice[run.stop_reason.code]}</span>
                  </div>}
                {run.state === "awaiting_plan_approval" && <div className="notice next-action"><strong>YOUR NEXT STEP</strong><span>{run.questions?.length ? "Answer the planner’s questions to unblock the plan." : "Review the plan, ask questions, then approve when ready."} <a href="#plan-review">Go to plan review ↓</a></span></div>}
                <div className="panel">
                  <div className="section-title">
                    <span className={"badge " + run.state}>
                      {label(run.state)}
                    </span>
                    <span>
                      {isLive ? "LIVE" : "SIMULATED"} · <code>{run.candidate || "No candidate yet"}</code>
                    </span>
                  </div>
                  <h2 className="run-title">{run.title}</h2><ExternalTicket ticket={run.ticket}/>
                  <p>{run.requirement}</p>
                  {isLive && <p className="run-provenance">Repository: {run.repository}<br />Base: {run.base || "Reading repository…"}</p>}
                  {run.pr && <div className="pr-unified-stack">
                    <PRSummary run={run} />
                    {run.automation_state ? <p>Manually linked merge · <code>{run.pr_lifecycle?.merge_commit_sha}</code>. Automation stopped at {label(run.automation_state)}. Original test and review records are unchanged.</p> :
                      <PRLifecycle key={run.id} run={run} onSelect={(id)=>{setSelected(id);setRun(null);}}/>}
                    <div className={"approval " + (["merged","pr_merged"].includes(run.state) ? "pr-success" : "")}>
                      <p>{["merged","pr_merged"].includes(run.state) ? "GitHub merge confirmed. Repository deployment status is not verified here." : run.state==="merge_unconfirmed" ? "Merge outcome is unconfirmed. Check GitHub before taking further action; do not blindly retry." : ["awaiting_checks","merging"].includes(run.state) ? "Automatic merge is authorized for this run. The controller checks GitHub CI, current policy, exact commit and branch rules before merging." : "Local tests and agent reviews passed. Check GitHub CI and complete human review before merging; this dashboard does not claim CI or merge has completed."}</p>
                      {run.merge_result&&<p>Merge commit: <code>{run.merge_result.sha}</code></p>}
                      {run.state==="awaiting_checks"&&<button disabled={busy||!online} onClick={()=>act("require_manual_merge")}>Require manual merge instead</button>}
                    </div>
                  </div>}
                  <ul className="criteria">
                    {run.criteria.map((c, i) => (
                      <li key={i}>
                        <code>AC-{i + 1}</code>
                        {c}
                      </li>
                    ))}
                  </ul>
                  <div className="meta">
                    <span>
                      Generation <b>{run.generation}</b>
                    </span>
                    <span>
                      {isLive ? "Execution" : "Spent"}{" "}
                      <b>
                        {run.spent}/{run.budget} {isLive ? "model calls" : "units"}
                      </b>
                    </span>
                    <span>
                      Reserved <b>{run.reserved}</b>
                    </span>
                    <span>
                      Repairs <b>{run.cycle}</b>
                    </span>
                    {isLive && !!run.model_usage?.length && <span>Estimated run cost <b>{run.estimated_cost_usd==null?'Pricing incomplete':'$'+run.estimated_cost_usd.toFixed(4)}</b></span>}
                    {isLive && !!run.model_usage?.length && <span>Reported tokens <b>{run.model_usage.reduce((sum, u) => sum + (typeof u.usage?.total_tokens === "number" ? u.usage.total_tokens : 0), 0).toLocaleString()}</b></span>}
                  </div>
                  {isLive && run.spending && <p className="helper">Estimated run limit ${(run.spending.limit_cents/100).toFixed(2)} · Five required roles ${(run.spending.required_cents/100).toFixed(2)} · Reserve per extra call ${(run.spending.extra_call_cents/100).toFixed(2)}</p>}
                  {isLive && run.discussion_enabled && <p className="helper">Discussion calls: {run.discussion_spent ?? 0}/{run.discussion_budget}. Completed or reserved calls: {run.spent + run.reserved + (run.discussion_spent ?? 0)}.</p>}
                  {isLive && run.operations?.filter(op=>op.outcome==="blocked_locally").map((op,i)=>
                    <p className="helper" key={i}>{label(op.activity)} stopped before the agent call. Its reservation was released. Other completed calls still count.</p>
                  )}
                  {isLive && terminal && run.reserved > 0 && <p className="warning">{run.reserved} call outcome(s) remain unconfirmed. The run has stopped; this does not mean a call is still running. Provider usage may have been incurred. Check diagnostic details before starting another paid run.</p>}
                  {isLive && run.estimated_cost_usd == null && run.recorded_cost_range_usd &&
                    <p className="helper">Recorded usage only · {run.recorded_cost_range_usd.map(cost => "$" + cost.toFixed(4)).join(" – ")}. Bounds use available cache pricing and exclude unreported calls.</p>}
                  {isLive && run.state === "awaiting_review_retry" && run.pending_reviews?.length && run.candidate &&
                    <div className="approval" role="region" aria-label="Retry inconclusive reviews">
                      <p>Retry {run.pending_reviews.map(label).join(" and ")} on commit <code>{run.candidate.slice(0, 10)}</code> within 24 hours. Planning and implementation will stay unchanged.</p>
                      <button className="primary" type="button" disabled={busy || !online || liveStatus.diskStatus === "blocked"}
                        onClick={() => void act("retry_reviews", {candidate: run.candidate, confirmed: true})}>
                        Authorize {run.pending_reviews.length} paid review {run.pending_reviews.length === 1 ? "call" : "calls"} and retry
                      </button>
                    </div>}
                  {isLive && !run.pr && !run.recovery_run_id && run.approved_plan && run.repository && run.backlog_item_id && run.approved_revision && ["needs_attention","expired","cancelled"].includes(run.state) &&
                    <ManualMerge key={run.id+":"+run.revision} run={run} disabled={!online || busy} onLinked={()=>setError("")}/>}
                  <RunRetry key={run.id} run={run} online={online && liveStatus.diskStatus !== "blocked"} busy={busy} onOpenRun={(id) => { setSelected(id); setRun(null); }} />
                  <div className="budget"><span>{isLive ? "Execution call limit (discussion tracked separately)" : "Simulation budget"} <b>{Math.max(0, run.budget - run.spent - run.reserved)} {isLive ? "calls" : "units"} available</b></span><meter min={0} max={run.budget} value={run.spent + run.reserved} aria-label={isLive ? "Spent and reserved execution calls" : "Spent and reserved simulation budget"} /></div>
                  {run.workflow_status &&
                    run.workflow_status !== "running" &&
                    run.workflow_status !== "completed" && (
                      <div className="error">
                        Workflow {run.workflow_status}. Evidence may be
                        incomplete; no completion is authorized.
                      </div>
                    )}
                  {!terminal && !isLive && (
                    <div className="actions">
                      <button
                        disabled={busy || !online}
                        onClick={() => {
                          setDraft(run.requirement);
                          setCriteriaDraft(run.criteria.join("\n"));
                          setRevise(!revise);
                        }}
                      >
                        Revise requirement
                      </button>
                      <button
                        type="button"
                        className="danger"
                        disabled={busy || !online}
                        onClick={() => setConfirmCancel(true)}
                      >
                        Cancel run
                      </button>
                    </div>
                  )}
                  {isLive && !terminal && <div className="actions"><button type="button" disabled={busy || !online || ["publishing", "merging", "cancelling"].includes(run.state)} onClick={() => setConfirmCancel(true)}>Cancel live run</button></div>}
                  {confirmCancel && !terminal && (
                    <div className="inline-confirm warning" role="region" aria-label="Confirm run cancellation">
                      <p>{isLive ? "Stop after the current bounded activity? Completed provider calls cannot be undone." : "Cancel this simulation? No external work will be affected."}</p>
                      <div className="actions">
                        <button type="button" className="danger" disabled={busy || !online} onClick={async () => { if (await act("cancel")) setConfirmCancel(false); }}>Confirm cancel</button>
                        <button type="button" disabled={busy} onClick={() => setConfirmCancel(false)}>Keep running</button>
                      </div>
                    </div>
                  )}
                  {revise && !isLive && (
                    <form
                      className="revision"
                      onSubmit={(e) => {
                        e.preventDefault();
                        act("revise", {
                          requirement: draft,
                          criteria: criteriaDraft
                            .split("\n")
                            .map((x) => x.trim())
                            .filter(Boolean),
                        });
                      }}
                    >
                      <label>
                        Updated requirement
                        <textarea
                          required
                          minLength={10}
                          maxLength={4000}
                          value={draft}
                          onChange={(e) => setDraft(e.target.value)}
                        />
                      </label>
                      <label>
                        Acceptance criteria
                        <textarea
                          required
                          value={criteriaDraft}
                          onChange={(e) => setCriteriaDraft(e.target.value)}
                        />
                      </label>
                      <p>
                        Saving invalidates the old plan and evidence. Approval
                        will be required again.
                      </p>
                      <button disabled={busy || !online}>
                        Save new requirement version
                      </button>
                    </form>
                  )}
                  <div className="run-utility-row">
                    <span className="helper">Evidence export</span>
                    <AuditExport id={run.id}/>
                  </div>
                </div>
                {run.plan && <PlanReview key={run.id} run={run} busy={busy} online={online && (!isLive || liveStatus.diskStatus !== "blocked")} act={act} />}
                {run.evidence.length > 0 && (
                  <div className="panel">
                    <div className="section-title">
                      <h2>Verification evidence</h2>
                      {isLive && run.evidence.filter(e=>e.kind==='unit_tests' && e.candidate===run.candidate && e.criteria_results?.length).map(e=>
                        <details key={e.kind}><summary>Acceptance criteria · independent tests</summary>
                          <p>Observed for {e.candidate}. Inspect assertions before accepting. Missing checks require review.</p>
                          {e.criteria_results!.map((c,i)=><div key={c.id}>
                            <strong>{c.id} · {c.status}</strong> {run.criteria[i]}
                            {c.cases.map((x,j)=><p className="helper" key={j}>{x.module} · {x.test} · {x.status}</p>)}
                          </div>)}
                        </details>)}
                      <span>{isLive ? "Candidate-bound execution and review results" : "Fixture results, not real tests"}</span>
                    </div>
                    <div className="evidence-grid">
                      {run.evidence.map((e) => (
                        <div className="evidence" key={e.kind}>
                          <div>
                            <strong>{label(e.kind)}</strong>
                            <span
                              className={
                                "result " +
                                (e.tests === 0 ? "failed" : e.status)
                              }
                            >
                              {e.tests === 0 ? "incomplete" : e.status}
                            </span>
                          </div>
                          {e.status==='passed'&&!e.findings?.length&&e.tests!==0?<Disclosure title="Execution details"><p>{e.summary}</p></Disclosure>:<p>{e.summary}</p>}{!!e.findings?.length && <><strong>Blocking findings</strong><ul>{e.findings.map((f, i) => <li key={i}>{f}</li>)}</ul></>}{!!e.advisories?.length && <><strong>Advisory notes</strong><ul>{e.advisories.map((f, i) => <li key={i}>{f}</li>)}</ul></>}
                          {e.tests !== null && (
                            <small>
                              {e.tests} {isLive ? "executed tests" : "simulated tests"} · {e.candidate}
                            </small>
                          )}
                        </div>
                      ))}
                    </div>
                    {run.state === "ready_for_review" && !isLive && (
                      <div className="approval">
                        <p>
                          The simulated gate passed. Acknowledging completes
                          this demo only.
                        </p>
                        <button
                          className="primary"
                          disabled={busy || !online}
                          onClick={() =>
                            act("accept_review", { candidate: run.candidate })
                          }
                        >
                          Acknowledge simulated review
                        </button>
                      </div>
                    )}
                  </div>
                )}
                {isLive && !!run.verification_failures?.length && <div className="panel"><h2>Verification failures</h2><p>Pre-publication checks. Repeated failures on unchanged inputs can stop repair early.</p><ul>{run.verification_failures.map((failure, i) => <li key={i}>{failure.code ? `${failure.path}:${failure.line} · ${failure.code}` : failure.kind}<pre style={{whiteSpace: "pre-wrap", overflowWrap: "anywhere"}}>{failure.summary}</pre></li>)}</ul></div>}
                {isLive && !!run.model_usage?.length && <div className="panel">
                  <h2>Model usage</h2>
                  <p>Reported tokens per completed call. Failed calls may incur usage not reported here.</p>
                  <ul>{run.model_usage.map((u, i) => {
                    const context = u.context_manifest;
                    return <li key={i}>
                      {label(u.role)} · {u.provider || "model provider"} / {u.model} · {u.usage.total_tokens ?? "unknown"} tokens
                      {context && <details className="source-context">
                        <summary>Source context · {context.included.length} file{context.included.length === 1 ? "" : "s"} · {context.bytes.toLocaleString()} of {context.limit.toLocaleString()} bytes</summary>
                        <p>Full files in the user message. Snippets and path references are excluded from this list.</p>
                        {!!context.near_limit.length && <p className="warning">Near the 60,000 character edit limit. Consider splitting changes to {context.near_limit.join(", ")}.</p>}
                        {context.included.map(path=><div key={path}><code>{path}</code>{context.planned.includes(path) && " · Required by plan"}</div>)}
                        {!!context.trimmed.length && <p>Optional files removed to fit the request · {context.trimmed.join(", ")}</p>}
                      </details>}
                    </li>;
                  })}</ul>
                </div>}
                <div className="panel">
                  <div className="section-title">
                    <h2>Run timeline</h2>
                    {isLive && <a href={`/v1/runs/${encodeURIComponent(run.id)}/diagnostics`} target="_blank" rel="noreferrer">View diagnostic details</a>}
                    {isLive && isSafeTraceUrl(run.trace?.trace_url) && (
                      <a href={run.trace!.trace_url!} target="_blank" rel="noopener noreferrer">
                        View Trace in LangSmith ↗
                      </a>
                    )}
                    <span>{run.events.length} recorded events</span>
                  </div>
                  <ol className="timeline">
                    {[...run.events].reverse().slice(0,6).map((e) => (
                      <li key={e.sequence}>
                        <div className="timeline-dot" />
                        <div>
                          <strong>{label(e.state)}</strong>
                          <p>{e.message}</p>
                        </div>
                        <time>
                          {new Date(e.timestamp).toLocaleTimeString()}
                        </time>
                      </li>
                    ))}
                  </ol>
                  {run.events.length>6&&<Disclosure key={run.id} title={`Earlier history (${run.events.length-6} events)`}><ol className="timeline">{[...run.events].reverse().slice(6).map(e=><li key={e.sequence}><div className="timeline-dot"/><div><strong>{label(e.state)}</strong><p>{e.message}</p></div><time>{new Date(e.timestamp).toLocaleTimeString()}</time></li>)}</ol></Disclosure>}
                </div>
              </>
            )}
          </section>
        </div>
        </>}
        <footer>
          {approvalLabel} · Manual merge{" "}
          <span>{updated ? "Last refreshed " + updated : "Connecting…"}</span>
        </footer>
      </main>
      {gateToast && (
        <div className="gate-toast panel" role="region" aria-label="Human approval notification" aria-live="polite">
          <div>
            <strong>{gateToast.state === "awaiting_plan_approval" ? "Plan ready for your approval" : gateToast.state === "awaiting_review_retry" ? "Review retry needs your approval" : "Ready for final review"}</strong>
            <p>{gateToast.title}</p>
          </div>
          <div className="actions">
            <button type="button" className="primary" onClick={() => { setSelected(gateToast.id); setRun(null); navigate("runs"); setGateToast(null); }}>
              Review now →
            </button>
            <button type="button" onClick={() => setGateToast(null)}>
              Dismiss
            </button>
          </div>
        </div>
      )}
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        workspaces={WORKSPACES.map((id) => ({
          id,
          title: {"product-owner":"Product Owner",epics:"Epics & Queue",analytics:"Analytics",board:"Delivery Board",runs:"Workflow runs",backlog:"Product backlog",tickets:"Ticket intake",repositories:"Repositories",models:"Model configuration",health:"System health"}[id],
          subtitle: workspaceSubtitle[id],
        }))}
        runs={runs}
        theme={theme}
        onNavigate={(id) => { if (id === "models") void loadModels(); navigate(id as Workspace); }}
        onSelectRun={openRun}
        onNewSimulation={openSimulationForm}
        onNewLive={openLiveForm}
        onToggleTheme={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
        onOpenGuide={openQuickStart}
      />
    </div>
    </DiskBlocked.Provider>
  );
}
createRoot(document.getElementById("root")!).render(<AuthGate><App /></AuthGate>);
