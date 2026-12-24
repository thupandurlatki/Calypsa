import { useEffect, useState, type FormEvent } from "react";

type Backup = {
  backup_id: string;
  schema_version: number;
  created_at: string | null;
  created_by: string;
  integrity_valid: boolean;
  verification: string;
};

type BackupPreview = {
  backup_id: string;
  mode: "additive_only";
  tables: Record<string, { would_add: number; unchanged: number; conflict: number }>;
  totals: { would_add: number; unchanged: number; conflict: number };
};

type RestoreAuthorization = {
  request_id: string;
  token: string;
  backup_id: string;
  expires_at: string | null;
  confirmation_phrase: string;
};

type ScheduledJob = {
  id: number;
  job_type: string;
  status: string;
  run_at: string | null;
  created_at: string | null;
  created_by: string | null;
  reviewed_by: string | null;
  review_note: string | null;
  attempts: number;
  max_attempts: number;
  last_error: string | null;
  channel_id: string | null;
  content_preview: string | null;
  delivered_message_id: string | null;
  delivery_resolution: string | null;
};

type JobsResponse = {
  jobs: ScheduledJob[];
  health: { total: number; status_counts: Record<string, number>; due_queued: number; expired_running: number; delivery_unknown: number } | null;
  can_manage: boolean;
  can_approve: boolean;
  can_schedule: boolean;
  can_request_schedule: boolean;
};

type Props = {
  guildId: string;
  canManageBackups: boolean;
  canManageAutomation: boolean;
  canSchedule: boolean;
  canRequestSchedule: boolean;
  canApproveSchedules: boolean;
};

async function apiRequest<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, { credentials: "same-origin", ...init });
  if (!response.ok) {
    let message = "The dashboard operation failed.";
    try {
      const body = await response.json() as { detail?: unknown };
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      // Use the generic message when the response is not JSON.
    }
    throw new Error(message);
  }
  if (response.status === 204) return undefined as T;
  return await response.json() as T;
}

function formatDate(value: string | null): string {
  if (!value) return "Unknown";
  const parsed = new Date(value);
  return Number.isFinite(parsed.getTime()) ? parsed.toLocaleString() : "Unknown";
}

export default function DashboardOperations({
  guildId, canManageBackups, canManageAutomation, canSchedule,
  canRequestSchedule, canApproveSchedules
}: Props) {
  const [open, setOpen] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [backups, setBackups] = useState<Backup[]>([]);
  const [jobs, setJobs] = useState<ScheduledJob[]>([]);
  const [jobsHealth, setJobsHealth] = useState<JobsResponse["health"]>(null);
  const [preview, setPreview] = useState<BackupPreview | null>(null);
  const [restoreAuthorization, setRestoreAuthorization] = useState<RestoreAuthorization | null>(null);
  const [restorePhrase, setRestorePhrase] = useState("");
  const [channelId, setChannelId] = useState("");
  const [messageContent, setMessageContent] = useState("");
  const [runAt, setRunAt] = useState("");
  const [requiresApproval, setRequiresApproval] = useState(!canSchedule && canRequestSchedule);

  const base = `/api/v1/guilds/${encodeURIComponent(guildId)}`;
  const canViewAutomation = canManageAutomation || canSchedule || canRequestSchedule || canApproveSchedules;

  async function refreshOperations() {
    setLoading(true);
    setError("");
    try {
      const backupPromise = canManageBackups
        ? apiRequest<{ backups: Backup[] }>(base + "/backups")
        : Promise.resolve({ backups: [] as Backup[] });
      const jobsPromise = canViewAutomation
        ? apiRequest<JobsResponse>(base + "/scheduled-jobs")
        : Promise.resolve(null);
      const [backupResult, jobsResult] = await Promise.all([backupPromise, jobsPromise]);
      setBackups(backupResult.backups);
      if (jobsResult) {
        setJobs(jobsResult.jobs);
        setJobsHealth(jobsResult.health);
      } else {
        setJobs([]);
        setJobsHealth(null);
      }
      setLoaded(true);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Server operations could not be loaded.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (open && !loaded) void refreshOperations();
    // The panel deliberately loads on demand to keep initial dashboard sign-in lightweight.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, loaded, guildId, canManageBackups, canViewAutomation]);

  async function createBackup() {
    setBusy(true); setError(""); setNotice(""); setPreview(null); setRestoreAuthorization(null);
    try {
      await apiRequest(base + "/backups", { method: "POST" });
      setNotice("A new configuration backup was created and integrity-checked.");
      setLoaded(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Backup creation failed.");
    } finally {
      setBusy(false);
    }
  }

  async function previewBackup(backupId: string) {
    setBusy(true); setError(""); setNotice(""); setRestoreAuthorization(null); setRestorePhrase("");
    try {
      const result = await apiRequest<BackupPreview>(
        base + "/backups/" + encodeURIComponent(backupId) + "/preview",
        { method: "POST" }
      );
      setPreview(result);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Backup preview failed.");
    } finally {
      setBusy(false);
    }
  }

  async function prepareRestore() {
    if (!preview || preview.totals.conflict > 0) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await apiRequest<RestoreAuthorization>(
        base + "/backups/" + encodeURIComponent(preview.backup_id) + "/restore-authorization",
        { method: "POST" }
      );
      setRestoreAuthorization(result);
      setRestorePhrase("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Restore authorization failed.");
    } finally {
      setBusy(false);
    }
  }

  async function applyRestore() {
    if (!restoreAuthorization || restorePhrase !== restoreAuthorization.confirmation_phrase) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await apiRequest<{ added: number; unchanged: number; conflicts: number }>(
        base + "/backups/restore",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            request_id: restoreAuthorization.request_id,
            token: restoreAuthorization.token,
            confirmation: restorePhrase
          })
        }
      );
      setNotice(`Additive restore completed: ${result.added} rows added, ${result.unchanged} unchanged.`);
      setRestoreAuthorization(null);
      setRestorePhrase("");
      setPreview(null);
      setLoaded(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Backup restore failed.");
    } finally {
      setBusy(false);
    }
  }

  async function createScheduledMessage(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!channelId.trim() || !messageContent.trim() || !runAt) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const response = await apiRequest<{ job: ScheduledJob; requires_approval: boolean }>(
        base + "/scheduled-jobs",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            channel_id: channelId.trim(),
            content: messageContent,
            run_at: new Date(runAt).toISOString(),
            requires_approval: requiresApproval
          })
        }
      );
      setNotice(response.requires_approval
        ? "Scheduled message submitted for independent staff approval."
        : `Scheduled message #${response.job.id} was queued.`);
      setMessageContent("");
      setLoaded(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Scheduled message could not be created.");
    } finally {
      setBusy(false);
    }
  }

  async function cancelJob(jobId: number) {
    setBusy(true); setError(""); setNotice("");
    try {
      await apiRequest(base + "/scheduled-jobs/" + jobId, { method: "DELETE" });
      setNotice(`Scheduled job #${jobId} was cancelled.`);
      setLoaded(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Scheduled job could not be cancelled.");
    } finally {
      setBusy(false);
    }
  }

  async function reviewJob(jobId: number, approve: boolean) {
    const decision = approve ? "approve" : "reject";
    if (!window.confirm(`Are you sure you want to ${decision} scheduled job #${jobId}?`)) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await apiRequest(base + "/scheduled-jobs/" + jobId + "/review", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approve })
      });
      setNotice(`Scheduled job #${jobId} was ${approve ? "approved" : "rejected"}.`);
      setLoaded(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Schedule review failed.");
    } finally {
      setBusy(false);
    }
  }

  async function retryJob(jobId: number) {
    if (!window.confirm("Retry this failed message? Only jobs that never crossed the Discord delivery boundary can be retried safely.")) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await apiRequest(base + "/scheduled-jobs/" + jobId + "/retry", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirmation: "I_CONFIRM_SAFE_RETRY" })
      });
      setNotice(`Scheduled job #${jobId} was re-queued.`);
      setLoaded(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Scheduled job retry failed.");
    } finally {
      setBusy(false);
    }
  }

  async function resolveJob(jobId: number, action: "sent" | "retry") {
    const message = action === "sent"
      ? "Confirm that you inspected Discord and the scheduled message was delivered."
      : "Retrying may post a duplicate message. Accept that duplicate-delivery risk?";
    if (!window.confirm(message)) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await apiRequest(base + "/scheduled-jobs/" + jobId + "/resolve", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action,
          confirmation: action === "sent" ? "I_VERIFIED_DELIVERY" : "I_ACCEPT_DUPLICATE_RISK"
        })
      });
      setNotice(`Delivery status for job #${jobId} was resolved as ${action}.`);
      setLoaded(false);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Delivery outcome could not be resolved.");
    } finally {
      setBusy(false);
    }
  }

  const canCreateSchedule = canSchedule || canRequestSchedule;
  if (!canManageBackups && !canViewAutomation) return null;

  return (
    <section className="operations-panel" aria-label="Server operations center">
      <div className="operations-heading">
        <div>
          <span className="panel-label">SERVER OPERATIONS</span>
          <h2>Operations center</h2>
          <p className="operations-summary">Backups, scheduled messages and controlled recovery tools in one place.</p>
        </div>
        <button type="button" className="secondary-button" aria-expanded={open}
          onClick={() => setOpen(value => !value)}>
          {open ? "Close operations" : "Open operations"}
        </button>
      </div>
      {open && (
        <div className="operations-content">
          {!loaded && !loading && <button type="button" className="secondary-button" onClick={() => void refreshOperations()}>Load server operations</button>}
          {loading && <p role="status" className="muted">Loading server operations…</p>}
          {canManageBackups && (
            <section className="operations-subpanel" aria-label="Configuration backups">
              <div className="operations-subheading">
                <div><h3>Configuration backups</h3><p>Versioned snapshots are checksummed and scoped to this server.</p></div>
                <button type="button" className="secondary-button" disabled={busy} onClick={() => void createBackup()}>
                  {busy ? "Working…" : "Create backup"}
                </button>
              </div>
              {backups.length ? (
                <ul className="operations-list" aria-label="Server backups">
                  {backups.map(item => (
                    <li key={item.backup_id}>
                      <div>
                        <strong>{formatDate(item.created_at)}</strong>
                        <span>Backup {item.backup_id.slice(0, 8)} · Schema {item.schema_version}</span>
                        <span className={item.integrity_valid ? "operation-good" : "operation-bad"}>
                          {item.integrity_valid ? "Integrity verified" : "Integrity check failed"}
                        </span>
                      </div>
                      <button type="button" className="secondary-button" disabled={busy || !item.integrity_valid}
                        onClick={() => void previewBackup(item.backup_id)}>Preview</button>
                    </li>
                  ))}
                </ul>
              ) : loaded && <p className="empty-state" role="status">No configuration backups exist for this server yet.</p>}
              {preview && (
                <div className="operation-preview" aria-label="Backup restore preview">
                  <h4>Restore preview · Additive only</h4>
                  <p>{preview.totals.would_add} rows can be added, {preview.totals.unchanged} are already present, and {preview.totals.conflict} conflicts were found.</p>
                  {preview.totals.conflict > 0
                    ? <p className="operation-bad">Restore is blocked until conflicts are resolved.</p>
                    : <button type="button" className="secondary-button" disabled={busy} onClick={() => void prepareRestore()}>Prepare restore confirmation</button>}
                  <ul className="operation-table-summary">
                    {Object.entries(preview.tables).filter(([, values]) => values.would_add || values.unchanged || values.conflict).map(([table, values]) => (
                      <li key={table}><code>{table}</code><span>+{values.would_add} · ={values.unchanged} · !{values.conflict}</span></li>
                    ))}
                  </ul>
                </div>
              )}
              {restoreAuthorization && (
                <div className="operation-confirm" aria-label="Confirm backup restore">
                  <strong>One-time restore authorization created</strong>
                  <p>This token is tied to your account and expires at {formatDate(restoreAuthorization.expires_at)}. The restore only adds compatible configuration; it does not overwrite current values.</p>
                  <label><span>Type {restoreAuthorization.confirmation_phrase}</span>
                    <input value={restorePhrase} onChange={event => setRestorePhrase(event.target.value)} />
                  </label>
                  <button type="button" className="danger-button" disabled={busy || restorePhrase !== restoreAuthorization.confirmation_phrase}
                    onClick={() => void applyRestore()}>Apply additive restore</button>
                </div>
              )}
            </section>
          )}
          {canViewAutomation && (
            <section className="operations-subpanel" aria-label="Scheduled automation">
              <div className="operations-subheading">
                <div><h3>Scheduled automation</h3><p>Queue a message for a server channel and review its delivery state.</p></div>
                {jobsHealth && <span className="guild-count">{jobsHealth.total} TOTAL JOBS</span>}
              </div>
              {canCreateSchedule && (
                <form className="operations-form" onSubmit={event => void createScheduledMessage(event)}>
                  <label><span>Discord channel ID</span><input inputMode="numeric" value={channelId}
                    onChange={event => setChannelId(event.target.value)} placeholder="Channel ID" required /></label>
                  <label><span>Send at</span><input type="datetime-local" value={runAt}
                    onChange={event => setRunAt(event.target.value)} required /></label>
                  <label className="operations-wide"><span>Message</span><textarea maxLength={2000} value={messageContent}
                    onChange={event => setMessageContent(event.target.value)} rows={3} required /></label>
                  {canRequestSchedule && (
                    <label className="operations-checkbox"><input type="checkbox" checked={requiresApproval}
                      onChange={event => setRequiresApproval(event.target.checked)} />
                      <span>Require independent staff approval</span>
                    </label>
                  )}
                  <button type="submit" className="secondary-button" disabled={busy || !channelId.trim() || !messageContent.trim() || !runAt}>
                    {busy ? "Saving…" : requiresApproval || !canSchedule ? "Submit schedule request" : "Schedule message"}
                  </button>
                </form>
              )}
              {jobsHealth && (
                <div className="operations-health">
                  <span>Queued: {jobsHealth.status_counts.queued ?? 0}</span>
                  <span>Pending approval: {jobsHealth.status_counts.pending_approval ?? 0}</span>
                  <span>Failed: {jobsHealth.status_counts.failed ?? 0}</span>
                  <span>Delivery review: {jobsHealth.delivery_unknown}</span>
                </div>
              )}
              {jobs.length ? (
                <ul className="operations-list" aria-label="Scheduled jobs">
                  {jobs.map(job => (
                    <li key={job.id}>
                      <div>
                        <strong>#{job.id} · {job.job_type.replaceAll("_", " ")} · {job.status.replaceAll("_", " ")}</strong>
                        <span>{formatDate(job.run_at)} · Channel {job.channel_id ?? "unknown"} · Attempts {job.attempts}/{job.max_attempts}</span>
                        {job.content_preview && <p>{job.content_preview}</p>}
                        {job.last_error && <small className="operation-bad">{job.last_error}</small>}
                        {job.review_note && <small>Review note: {job.review_note}</small>}
                      </div>
                      <div className="operation-actions">
                        {(job.status === "queued" || job.status === "pending_approval") && (
                          <button type="button" className="secondary-button" disabled={busy} onClick={() => void cancelJob(job.id)}>Cancel</button>
                        )}
                        {canApproveSchedules && job.status === "pending_approval" && job.created_by !== null && (
                          <>
                            <button type="button" className="secondary-button" disabled={busy} onClick={() => void reviewJob(job.id, true)}>Approve</button>
                            <button type="button" className="danger-button" disabled={busy} onClick={() => void reviewJob(job.id, false)}>Reject</button>
                          </>
                        )}
                        {canManageAutomation && job.status === "failed" && (
                          <button type="button" className="secondary-button" disabled={busy} onClick={() => void retryJob(job.id)}>Safe retry</button>
                        )}
                        {canManageAutomation && job.status === "delivery_unknown" && (
                          <>
                            <button type="button" className="secondary-button" disabled={busy} onClick={() => void resolveJob(job.id, "sent")}>Mark delivered</button>
                            <button type="button" className="danger-button" disabled={busy} onClick={() => void resolveJob(job.id, "retry")}>Retry (duplicate risk)</button>
                          </>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
              ) : loaded && <p className="empty-state" role="status">No scheduled jobs are available for this account.</p>}
            </section>
          )}
          {error && <p className="error" role="alert">{error}</p>}
          {notice && <p className="operation-good" role="status">{notice}</p>}
          <button type="button" className="secondary-button" disabled={loading || busy} onClick={() => { setLoaded(false); setNotice(""); }}>
            Refresh operations
          </button>
        </div>
      )}
    </section>
  );
}
