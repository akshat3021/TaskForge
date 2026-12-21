import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import {
  ApiError, getMonitoring, validToken, validUuid, jobPath, workerPath, attemptPath,
  JOB_STATES, WORKER_STATES, PAGE_SIZE, MAX_OFFSET,
} from "./api";
import type { Overview, Page, WorkerPage, Job, JobStatus, WorkerHealth, Attempt } from "./api";
import { dateTime, duration, shortId, successRate } from "./format";
import { usePolling } from "./usePolling";
import type { Resource } from "./usePolling";

type View = "Overview" | "Jobs" | "Workers";
type Props = { token: string; onUnauthorized: () => void; refresh: number };
const number = (n: number) => n.toLocaleString();
const labels: Record<string, string> = { QUEUED: "Queued", RUNNING: "Running", RETRY_WAIT: "Retry wait", SUCCEEDED: "Succeeded", DEAD_LETTER: "Dead letter", ONLINE: "Online", OFFLINE: "Offline", STOPPED: "Stopped" };
const tone: Record<string, string> = { QUEUED: "amber", RUNNING: "blue", RETRY_WAIT: "purple", SUCCEEDED: "green", DEAD_LETTER: "red", ONLINE: "green", OFFLINE: "amber", STOPPED: "muted" };

function Status({ value }: { value: string }) {
  return <span className={`status ${tone[value] ?? "muted"}`}><span className="dot"/>{labels[value] ?? value.replaceAll("_", " ")}</span>;
}
function Brand() {
  return <div className="brand"><div className="brand-mark"><i/><i/><i/></div><div><b>TaskForge</b><span>Operations console</span></div></div>;
}
function Login({ onLogin, message }: { onLogin: (token: string) => void; message: string }) {
  const [token, setToken] = useState("");
  const [error, setError] = useState(message);
  const [busy, setBusy] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => () => controller.current?.abort(), []);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    const value = token.trim();
    if (!validToken(value)) { setError("Enter a valid local operator token."); return; }
    setBusy(true); setError("");
    const abort = new AbortController(); controller.current = abort;
    try {
      await getMonitoring<Overview>(value, "/overview", abort.signal);
      if (!abort.signal.aborted) { setToken(""); onLogin(value); }
    } catch (problem) {
      if (!abort.signal.aborted) setError(problem instanceof ApiError ? problem.message : "Unable to connect.");
    } finally {
      if (!abort.signal.aborted) setBusy(false);
    }
  }
  return <main className="login">
    <div className="login-intro"><Brand/><h1>Observe your job engine.</h1><p>Queue, execution and worker health from your local PostgreSQL instance.</p>
      <div className="login-flow"><span>API</span><i/><span>PostgreSQL</span><i/><span>Workers</span></div>
      <div className="local-note"><span className="dot"/> Local development · Read-only monitoring</div>
    </div>
    <form className="login-form panel" onSubmit={submit}>
      <h2>Operator sign in</h2><p>Use the monitoring token configured in TaskForge.</p>
      <label htmlFor="operator">Operator token</label>
      <input id="operator" type="password" value={token} onChange={event => setToken(event.target.value)}
        autoComplete="off" spellCheck={false} placeholder="tfo_…" required disabled={busy}/>
      {error && <div role="alert" className="error">{error}</div>}
      <button className="primary" disabled={busy}>{busy ? "Connecting…" : "Connect to engine"}</button>
      <small>Token is kept only in memory. Reloading or signing out clears the session.</small>
    </form>
  </main>;
}
function ResourceStatus<T>({ resource }: { resource: Resource<T> }) {
  return <div className="resource-status" aria-live="polite">
    {resource.loading ? "Loading snapshot…" : resource.error
      ? <span className="error">{resource.data ? "Stale snapshot · " : ""}{resource.error}</span>
      : resource.updated ? `Updated ${resource.updated.toLocaleTimeString()}` : ""}
  </div>;
}
function Metric({ label, value, detail, accent = "" }: { label: string; value: string | number; detail: string; accent?: string }) {
  return <article className="metric panel"><span>{label}</span><strong className={accent}>{value}</strong><small>{detail}</small></article>;
}
function Distribution({ title, rows }: { title: string; rows: { label: string; value: number; color: string }[] }) {
  const total = rows.reduce((sum, row) => sum + row.value, 0);
  return <section className="panel distribution"><h2>{title}</h2>
    <div className="distribution-total"><strong>{number(total)}</strong><span>total records</span></div>
    <div className="segments" role="img" aria-label={rows.map(row => `${row.label}: ${row.value}`).join(", ")}>
      {rows.map(row => <div key={row.label} className={row.color} style={{ flex: total ? row.value : 0 }}/>)}
    </div>
    <div className="legend">{rows.map(row => <div key={row.label}><span className={`legend-dot ${row.color}`}/><span>{row.label}</span><b>{number(row.value)}</b><small>{total ? (row.value / total * 100).toFixed(1) : "0"}%</small></div>)}</div>
  </section>;
}
function OverviewScreen(props: Props & { onDeadLetters: () => void }) {
  const resource = usePolling<Overview>(props.token, "/overview", props.onUnauthorized, props.refresh);
  const d = resource.data;
  return <>
    <ResourceStatus resource={resource}/>
    {d && <>
      <div className="metrics">
        <Metric label="Ready to run" value={number(d.jobs.due)} detail={`${number(d.jobs.scheduled)} scheduled for later`} accent="amber"/>
        <Metric label="Running" value={number(d.jobs.running)} detail={`${number(d.jobs.expired_running)} expired assignments`} accent="blue"/>
        <Metric label="Online workers" value={number(d.workers.online)} detail={`${number(d.workers.offline)} offline · ${number(d.workers.stopped)} stopped`} accent="green"/>
        <Metric label="Success rate · 24h" value={successRate(d.jobs.succeeded_24h, d.jobs.dead_letter_24h)} detail={`${number(d.jobs.succeeded_24h + d.jobs.dead_letter_24h)} terminal jobs`}/>
      </div>
      <div className="two-col">
        <Distribution title="Queue status" rows={JOB_STATES.map(state => ({ label: labels[state], value: d.jobs[state.toLowerCase() as "queued" | "running" | "retry_wait" | "succeeded" | "dead_letter"], color: tone[state] }))}/>
        <Distribution title="Worker health" rows={WORKER_STATES.map(state => ({label: labels[state], value: d.workers[state.toLowerCase() as "online" | "offline" | "stopped"], color: tone[state] }))}/>
      </div>
      <section className="panel analytics"><div className="section-head"><h2>Execution window</h2><span>Trailing 24 hours</span></div>
        <div className="analytics-grid">
          <div><label>Mean successful attempt</label><strong>{duration(d.attempts.mean_success_duration_ms_24h)}</strong><small>{number(d.attempts.succeeded_24h)} successful attempts</small></div>
          <div><label>Mean submission to first claim</label><strong>{duration(d.mean_submission_to_first_claim_ms_24h)}</strong><small>Includes scheduled waiting</small></div>
          <div><label>Finished attempts</label><strong>{number(d.attempts.finished_24h)}</strong><small>{number(d.attempts.retryable_24h)} retryable errors</small></div>
        </div><p className="footnote">Window: {dateTime(d.window_started_at)} → {dateTime(d.evaluated_at)}. A dash means no observations.</p>
      </section>
      <section className="panel dead"><div><h2>Dead letters</h2><p>{number(d.jobs.dead_letter)} retained failed jobs · {number(d.jobs.dead_letter_24h)} in the last 24 hours</p></div><button onClick={props.onDeadLetters}>Inspect jobs →</button></section>
    </>}
  </>;
}
function Table({ headings, children }: { headings: string[]; children: ReactNode }) {
  return <div className="table-scroll"><table><thead><tr>{headings.map(h => <th key={h}>{h}</th>)}</tr></thead><tbody>{children}</tbody></table></div>;
}
function Pager({ offset, page, setOffset }: { offset: number; page: Page<unknown>; setOffset: (n: number) => void }) {
  return <div className="pager"><span>{page.items.length ? `${offset + 1}–${offset + page.items.length}` : "No rows"} · page {Math.floor(offset / PAGE_SIZE) + 1}</span><div>
    <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>Previous</button>
    <button disabled={!page.has_more || offset + PAGE_SIZE > MAX_OFFSET} onClick={() => setOffset(offset + PAGE_SIZE)}>Next</button></div></div>;
}
function AttemptPanel(props: Props & { job: Job; onClose: () => void }) {
  const resource = usePolling<Page<Attempt>>(props.token, attemptPath(props.job.id), props.onUnauthorized, props.refresh);
  return <section className="panel attempt-panel" aria-label="Attempt history">
    <div className="section-head"><div><h2>Attempt history · {props.job.task_type}</h2><code className="wrap">{props.job.id}</code></div><button onClick={props.onClose}>Close</button></div>
    <ResourceStatus resource={resource}/>
    {resource.data && (resource.data.items.length ? <Table headings={["Attempt", "Outcome", "Worker", "Started", "Finished", "Duration"]}>
      {resource.data.items.map(a => <tr key={a.id}><td>{a.attempt_number}</td><td>{a.outcome ? <Status value={a.outcome}/> : "In progress"}</td><td title={a.worker_id}><code>{shortId(a.worker_id)}</code></td><td>{dateTime(a.started_at)}</td><td>{dateTime(a.finished_at)}</td><td>{duration(a.duration_ms)}</td></tr>)}
    </Table> : <p className="empty">No attempts recorded yet.</p>)}
  </section>;
}
function JobsScreen(props: Props & { defaultStatus: JobStatus | "" }) {
  const [status, setStatus] = useState<JobStatus | "">(props.defaultStatus);
  const [draft, setDraft] = useState("");
  const [project, setProject] = useState("");
  const [filterError, setFilterError] = useState("");
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState<Job | null>(null);
  const resource = usePolling<Page<Job>>(props.token, jobPath(offset, status, project), props.onUnauthorized, props.refresh);
  function filter(event: FormEvent) {
    event.preventDefault();
    const value = draft.trim();
    if (value && !validUuid(value)) { setFilterError("Enter a valid project UUID."); return; }
    setFilterError(""); setProject(value); setOffset(0); setSelected(null);
  }
  return <>
    <section className="panel listing">
      <div className="section-head"><h2>Job explorer</h2><span>Metadata only</span></div>
      <div className="filters"><label>Status<select value={status} onChange={e => { setStatus(e.target.value as JobStatus | ""); setOffset(0); setSelected(null); }}><option value="">All statuses</option>{JOB_STATES.map(s => <option key={s} value={s}>{labels[s]}</option>)}</select></label>
      <form onSubmit={filter}><label htmlFor="project">Project UUID</label><div className="filter-line"><input id="project" value={draft} onChange={e => setDraft(e.target.value)} placeholder="All projects"/><button>Apply</button><button type="button" onClick={() => { setDraft(""); setProject(""); setOffset(0); setFilterError(""); setSelected(null); }}>Clear</button></div></form></div>
      {filterError && <p className="error" role="alert">{filterError}</p>}
      <ResourceStatus resource={resource}/>
      {resource.data && <>{resource.data.items.length ? <Table headings={["Task / ID", "Status", "Project", "Priority", "Attempts", "Available", "Action"]}>
        {resource.data.items.map(job => <tr key={job.id}><td><b>{job.task_type}</b><code className="sub" title={job.id}>{shortId(job.id)}</code></td><td><Status value={job.status}/></td><td title={job.project_id}><code>{shortId(job.project_id)}</code></td><td>{job.priority}</td><td>{job.attempt_count}/{job.max_attempts}</td><td>{dateTime(job.available_at)}</td><td><button className="small-button" onClick={() => setSelected(job)}>Attempts</button></td></tr>)}
      </Table> : <p className="empty">No jobs match these filters.</p>}<Pager offset={offset} page={resource.data} setOffset={n => { setOffset(n); setSelected(null); }}/></>}
    </section>
    {selected && <AttemptPanel key={selected.id} {...props} job={selected} onClose={() => setSelected(null)}/>}
  </>;
}
function WorkersScreen(props: Props) {
  const [health, setHealth] = useState<WorkerHealth | "">("");
  const [offset, setOffset] = useState(0);
  const resource = usePolling<WorkerPage>(props.token, workerPath(offset, health), props.onUnauthorized, props.refresh);
  return <section className="panel listing"><div className="section-head"><h2>Worker fleet</h2><span>{resource.data ? `Offline after ${resource.data.offline_after_seconds}s` : "Heartbeat monitoring"}</span></div>
    <div className="filters"><label>Health<select value={health} onChange={e => { setHealth(e.target.value as WorkerHealth | ""); setOffset(0); }}><option value="">All workers</option>{WORKER_STATES.map(s => <option key={s} value={s}>{labels[s]}</option>)}</select></label></div>
    <ResourceStatus resource={resource}/>
    {resource.data && <>{resource.data.items.length ? <Table headings={["Worker", "Health", "Lifecycle", "Last heartbeat", "Age", "Job assignment", "Lease"]}>
      {resource.data.items.map(w => <tr key={w.id}><td><b>{w.name}</b><code title={w.id} className="sub">{shortId(w.id)}</code></td><td><Status value={w.health}/></td><td>{w.shutdown_state}</td><td>{dateTime(w.last_heartbeat_at)}</td><td>{duration(w.heartbeat_age_seconds * 1000)}</td><td title={w.current_job_id ?? ""}><code>{shortId(w.current_job_id)}</code></td><td>{w.current_job_lease_valid === null ? "—" : w.current_job_lease_valid ? "Valid" : "Expired"}</td></tr>)}
    </Table> : <p className="empty">No workers match this filter.</p>}<Pager offset={offset} page={resource.data} setOffset={setOffset}/><p className="footnote">Offline health is observational; it does not itself recover jobs or prove ownership was lost.</p></>}
  </section>;
}
export function App() {
  const [token, setToken] = useState("");
  const [message, setMessage] = useState("");
  const [view, setView] = useState<View>("Overview");
  const [defaultStatus, setDefaultStatus] = useState<JobStatus | "">("");
  const [refresh, setRefresh] = useState(0);
  const onUnauthorized = useCallback(() => { setMessage("Operator session rejected. Sign in again."); setToken(""); }, []);
  function navigate(next: View) { setDefaultStatus(""); setView(next); }
  if (!token) return <Login message={message} onLogin={value => { setMessage(""); setView("Overview"); setToken(value); }}/>;
  const props = { token, onUnauthorized, refresh };
  return <div className="shell"><aside className="sidebar"><Brand/><nav aria-label="Console navigation">{(["Overview", "Jobs", "Workers"] as const).map((v, i) => <button key={v} aria-current={view === v ? "page" : undefined} className={view === v ? "active" : ""} onClick={() => navigate(v)}><span className="nav-symbol">{["▦", "≡", "◉"][i]}</span>{v}</button>)}</nav><div className="sidebar-bottom"><span className="dot"/> Local operator<br/><small>Read-only session</small><button onClick={() => { setToken(""); setMessage(""); }}>Sign out</button></div></aside>
    <main className="content"><header><div><div className="breadcrumb">TaskForge / Operations</div><h1>{view === "Jobs" ? "Jobs & attempts" : view === "Workers" ? "Workers" : "System overview"}</h1></div><div className="header-actions"><span className="poll-label"><span className="dot"/> Polling every 10s</span><button onClick={() => setRefresh(r => r + 1)}>↻ Refresh</button></div></header>
    {view === "Overview" && <OverviewScreen {...props} onDeadLetters={() => { setDefaultStatus("DEAD_LETTER"); setView("Jobs"); }}/>}
    {view === "Jobs" && <JobsScreen key={defaultStatus} {...props} defaultStatus={defaultStatus}/>}
    {view === "Workers" && <WorkersScreen {...props}/>}
    <footer>TaskForge · Local operational snapshots · All times displayed in browser timezone</footer></main></div>;
}
