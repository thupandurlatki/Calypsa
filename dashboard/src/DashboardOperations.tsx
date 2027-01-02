import { useEffect, useRef, useState, type FormEvent } from "react";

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

type DiscordAssignableRole = { id: string; name: string; position: number; color: number };

type MassbanRequest = {
  id: number;
  requester_id: string;
  target_user_ids: string[];
  target_count: number;
  reason: string;
  status: string;
  created_at: string | null;
  expires_at: string | null;
  reviewer_id: string | null;
  reviewed_at: string | null;
  review_note: string | null;
  results: { target_id: string; status: string; case_number: number | null; message: string }[];
  can_review: boolean;
};

type Props = {
  guildId: string;
  canManageBackups: boolean;
  canManageAutomation: boolean;
  canSchedule: boolean;
  canRequestSchedule: boolean;
  canApproveSchedules: boolean;
  canRequestMassban: boolean;
  canReviewMassban: boolean;
  canExecuteMassban: boolean;
  canBypassMassban: boolean;
  canViewCaseNotes: boolean;
  canAddCaseNotes: boolean;
  canModerateWarn: boolean;
  canModerateTimeout: boolean;
  canModerateKick: boolean;
  canModerateBan: boolean;
  canModerateSoftban: boolean;
  canManageDiscordRoles: boolean;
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
  canRequestSchedule, canApproveSchedules, canRequestMassban,
  canReviewMassban, canExecuteMassban, canBypassMassban, canViewCaseNotes, canAddCaseNotes,
  canModerateWarn, canModerateTimeout, canModerateKick, canModerateBan, canModerateSoftban,
  canManageDiscordRoles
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
  const [massbanRequests, setMassbanRequests] = useState<MassbanRequest[]>([]);
  const [massbanTargets, setMassbanTargets] = useState("");
  const [massbanReason, setMassbanReason] = useState("");
  const [massbanConfirmation, setMassbanConfirmation] = useState("");
  const [massbanBypassEnabled, setMassbanBypassEnabled] = useState(false);
  const [caseNumberInput, setCaseNumberInput] = useState("");
  const [caseNotes, setCaseNotes] = useState<{ id: number; author_user_id: string; note: string; created_at: string | null }[]>([]);
  const [caseNotesLoadedFor, setCaseNotesLoadedFor] = useState<number | null>(null);
  const [caseNoteDraft, setCaseNoteDraft] = useState("");
  const [moderationTargetId, setModerationTargetId] = useState("");
  const [moderationAction, setModerationAction] = useState<"warn" | "timeout" | "kick" | "ban" | "softban">(() => canModerateWarn ? "warn" : canModerateTimeout ? "timeout" : canModerateKick ? "kick" : canModerateBan ? "ban" : "softban");
  const [moderationReason, setModerationReason] = useState("");
  const [moderationDuration, setModerationDuration] = useState("3600");
  const [moderationConfirmation, setModerationConfirmation] = useState("");
  const [discordRoleName, setDiscordRoleName] = useState("");
  const [discordRoleColor, setDiscordRoleColor] = useState("#5865F2");
  const [discordRoleConfirmation, setDiscordRoleConfirmation] = useState("");
  const [discordRoleAssignmentTarget, setDiscordRoleAssignmentTarget] = useState("");
  const [discordRoleAssignmentRole, setDiscordRoleAssignmentRole] = useState("");
  const [discordRoleCatalog, setDiscordRoleCatalog] = useState<DiscordAssignableRole[]>([]);
  const [discordRoleSearch, setDiscordRoleSearch] = useState("");
  const [discordRoleCatalogLoading, setDiscordRoleCatalogLoading] = useState(false);
  const [discordRoleCatalogError, setDiscordRoleCatalogError] = useState("");
  const [discordRoleAssignmentAction, setDiscordRoleAssignmentAction] = useState<"assign" | "revoke">("assign");
  const [discordRoleAssignmentReason, setDiscordRoleAssignmentReason] = useState("");
  const [discordRoleAssignmentConfirmation, setDiscordRoleAssignmentConfirmation] = useState("");
  const [preview, setPreview] = useState<BackupPreview | null>(null);
  const [restoreAuthorization, setRestoreAuthorization] = useState<RestoreAuthorization | null>(null);
  const [restorePhrase, setRestorePhrase] = useState("");
  const [channelId, setChannelId] = useState("");
  const [messageContent, setMessageContent] = useState("");
  const [runAt, setRunAt] = useState("");
  const [requiresApproval, setRequiresApproval] = useState(!canSchedule && canRequestSchedule);
  const loadGeneration = useRef(0);
  const activeGuildId = useRef(guildId);
  const guildGeneration = useRef(0);
  activeGuildId.current = guildId;

  function isCurrentGuild(operationGuildId: string, operationGeneration: number): boolean {
    return activeGuildId.current === operationGuildId && guildGeneration.current === operationGeneration;
  }

  const base = `/api/v1/guilds/${encodeURIComponent(guildId)}`;
  const canViewAutomation = canManageAutomation || canSchedule || canRequestSchedule || canApproveSchedules;
  const canViewMassban = canRequestMassban || canReviewMassban;
  const canViewCaseNoteTools = canViewCaseNotes || canAddCaseNotes;
  const canViewModerationActions = canModerateWarn || canModerateTimeout || canModerateKick || canModerateBan || canModerateSoftban;
  const canViewDiscordRoleCreate = canManageDiscordRoles;

  async function refreshOperations() {
    const generation = ++loadGeneration.current;
    setLoading(true);
    setError("");
    try {
      const backupPromise = canManageBackups
        ? apiRequest<{ backups: Backup[] }>(base + "/backups")
        : Promise.resolve({ backups: [] as Backup[] });
      const jobsPromise = canViewAutomation
        ? apiRequest<JobsResponse>(base + "/scheduled-jobs")
        : Promise.resolve(null);
      const massbanPromise = canViewMassban
        ? apiRequest<{ requests: MassbanRequest[] }>(base + "/massban-requests")
        : Promise.resolve({ requests: [] as MassbanRequest[] });
      const [backupResult, jobsResult, massbanResult] = await Promise.all([
        backupPromise, jobsPromise, massbanPromise
      ]);
      if (generation !== loadGeneration.current) return;
      setBackups(backupResult.backups);
      if (jobsResult) {
        setJobs(jobsResult.jobs);
        setJobsHealth(jobsResult.health);
      } else {
        setJobs([]);
        setJobsHealth(null);
      }
      setMassbanRequests(massbanResult.requests);
      setLoaded(true);
      if (canManageDiscordRoles) {
        setDiscordRoleCatalog([]);
        setDiscordRoleAssignmentRole("");
        setDiscordRoleCatalogLoading(true);
        setDiscordRoleCatalogError("");
        void apiRequest<{ roles: DiscordAssignableRole[] }>(base + "/roles/catalog")
          .then(result => {
            if (generation !== loadGeneration.current) return;
            if (!Array.isArray(result.roles)) throw new Error("Discord role catalog returned an invalid response.");
            setDiscordRoleCatalog(result.roles);
          })
          .catch(reason => {
            if (generation !== loadGeneration.current) return;
            setDiscordRoleCatalog([]);
            setDiscordRoleCatalogError(reason instanceof Error ? reason.message : "Discord roles could not be loaded.");
          })
          .finally(() => {
            if (generation === loadGeneration.current) setDiscordRoleCatalogLoading(false);
          });
      } else {
        setDiscordRoleCatalog([]);
        setDiscordRoleCatalogError("");
        setDiscordRoleCatalogLoading(false);
      }
    } catch (reason) {
      if (generation !== loadGeneration.current) return;
      setError(reason instanceof Error ? reason.message : "Server operations could not be loaded.");
    } finally {
      if (generation === loadGeneration.current) setLoading(false);
    }
  }

  useEffect(() => {
    guildGeneration.current += 1;
    loadGeneration.current += 1;
    setLoaded(false);
    setLoading(false);
    setBusy(false);
    setError("");
    setNotice("");
    setBackups([]);
    setJobs([]);
    setJobsHealth(null);
    setMassbanRequests([]);
    setMassbanTargets("");
    setMassbanReason("");
    setMassbanConfirmation("");
    setMassbanBypassEnabled(false);
    setCaseNumberInput("");
    setCaseNotes([]);
    setCaseNotesLoadedFor(null);
    setCaseNoteDraft("");
    setModerationTargetId("");
    setModerationAction(canModerateWarn ? "warn" : canModerateTimeout ? "timeout" : canModerateKick ? "kick" : canModerateBan ? "ban" : "softban");
    setModerationReason("");
    setModerationDuration("3600");
    setModerationConfirmation("");
    setDiscordRoleName("");
    setDiscordRoleColor("#5865F2");
    setDiscordRoleConfirmation("");
    setDiscordRoleAssignmentTarget("");
    setDiscordRoleAssignmentRole("");
    setDiscordRoleCatalog([]);
    setDiscordRoleSearch("");
    setDiscordRoleCatalogLoading(false);
    setDiscordRoleCatalogError("");
    setDiscordRoleAssignmentAction("assign");
    setDiscordRoleAssignmentReason("");
    setDiscordRoleAssignmentConfirmation("");
    setPreview(null);
    setRestoreAuthorization(null);
    setRestorePhrase("");
    setChannelId("");
    setMessageContent("");
    setRunAt("");
    setRequiresApproval(!canSchedule && canRequestSchedule);
    return () => {
      guildGeneration.current += 1;
      loadGeneration.current += 1;
    };
    // Guild-scoped operation state must never survive a server switch.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [guildId]);

  useEffect(() => {
    if (open && !loaded) void refreshOperations();
    // The panel deliberately loads on demand to keep initial dashboard sign-in lightweight.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, loaded, guildId, canManageBackups, canViewAutomation, canViewMassban, canViewModerationActions, canViewDiscordRoleCreate]);

  async function createBackup() {
    const operationGuildId = guildId;
    const operationGeneration = guildGeneration.current;
    setBusy(true); setError(""); setNotice(""); setPreview(null); setRestoreAuthorization(null);
    try {
      await apiRequest(base + "/backups", { method: "POST" });
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setNotice("A new configuration backup was created and integrity-checked.");
      setLoaded(false);
    } catch (reason) {
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setError(reason instanceof Error ? reason.message : "Backup creation failed.");
    } finally {
      if (isCurrentGuild(operationGuildId, operationGeneration)) setBusy(false);
    }
  }

  async function previewBackup(backupId: string) {
    const operationGuildId = guildId;
    const operationGeneration = guildGeneration.current;
    setBusy(true); setError(""); setNotice(""); setRestoreAuthorization(null); setRestorePhrase("");
    try {
      const result = await apiRequest<BackupPreview>(
        base + "/backups/" + encodeURIComponent(backupId) + "/preview",
        { method: "POST" }
      );
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setPreview(result);
    } catch (reason) {
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setError(reason instanceof Error ? reason.message : "Backup preview failed.");
    } finally {
      if (isCurrentGuild(operationGuildId, operationGeneration)) setBusy(false);
    }
  }

  async function prepareRestore() {
    const operationGuildId = guildId;
    const operationGeneration = guildGeneration.current;
    if (!preview || preview.totals.conflict > 0) return;
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await apiRequest<RestoreAuthorization>(
        base + "/backups/" + encodeURIComponent(preview.backup_id) + "/restore-authorization",
        { method: "POST" }
      );
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setRestoreAuthorization(result);
      setRestorePhrase("");
    } catch (reason) {
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setError(reason instanceof Error ? reason.message : "Restore authorization failed.");
    } finally {
      if (isCurrentGuild(operationGuildId, operationGeneration)) setBusy(false);
    }
  }

  async function applyRestore() {
    const operationGuildId = guildId;
    const operationGeneration = guildGeneration.current;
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
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setNotice(`Additive restore completed: ${result.added} rows added, ${result.unchanged} unchanged.`);
      setRestoreAuthorization(null);
      setRestorePhrase("");
      setPreview(null);
      setLoaded(false);
    } catch (reason) {
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setError(reason instanceof Error ? reason.message : "Backup restore failed.");
    } finally {
      if (isCurrentGuild(operationGuildId, operationGeneration)) setBusy(false);
    }
  }

  async function createScheduledMessage(event: FormEvent<HTMLFormElement>) {
    const operationGuildId = guildId;
    const operationGeneration = guildGeneration.current;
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
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setNotice(response.requires_approval
        ? "Scheduled message submitted for independent staff approval."
        : `Scheduled message #${response.job.id} was queued.`);
      setMessageContent("");
      setLoaded(false);
    } catch (reason) {
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setError(reason instanceof Error ? reason.message : "Scheduled message could not be created.");
    } finally {
      if (isCurrentGuild(operationGuildId, operationGeneration)) setBusy(false);
    }
  }

  async function queueDiscordRoleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const operationGuildId = guildId;
    const operationGeneration = guildGeneration.current;
    const name = discordRoleName.trim();
    if (
      !name || name.length > 100 || name.toLowerCase() === "@everyone" || name.toLowerCase() === "@here"
      || /[\x00-\x1f\x7f]/.test(name)
    ) {
      setError("Role name must contain 1–100 printable characters.");
      return;
    }
    if (!/^#[0-9a-fA-F]{6}$/.test(discordRoleColor)) {
      setError("Choose a six-digit hex colour.");
      return;
    }
    if (discordRoleConfirmation !== "CREATE DISCORD ROLE") {
      setError("Type CREATE DISCORD ROLE to confirm this action.");
      return;
    }
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await apiRequest<{ job_id:number; status:string; name:string; queued:boolean }>(
        base + "/discord-roles",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            name,
            color_hex: discordRoleColor,
            confirmation: discordRoleConfirmation
          })
        }
      );
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setNotice(
        `Discord role "${result.name}" was queued as job #${result.job_id}. `
        + "The bot creates it with no permissions, no hoist and no mentionable flag after rechecking live roles.manage and Discord Manage Roles."
      );
      setDiscordRoleName("");
      setDiscordRoleConfirmation("");
      setLoaded(false);
    } catch (reason) {
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setError(reason instanceof Error ? reason.message : "Discord role creation could not be queued.");
    } finally {
      if (isCurrentGuild(operationGuildId, operationGeneration)) setBusy(false);
    }
  }

  async function queueDiscordRoleAssignment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const operationGuildId = guildId;
    const operationGeneration = guildGeneration.current;
    const target = discordRoleAssignmentTarget.trim();
    const role = discordRoleAssignmentRole.trim();
    const validSnowflake = (value: string) => {
      if (!/^[0-9]{1,19}$/.test(value)) return false;
      const parsed = BigInt(value);
      return parsed >= 1n && parsed <= 9223372036854775807n && value === parsed.toString();
    };
    if (!validSnowflake(target) || !validSnowflake(role)) {
      setError("Enter valid Discord member and role IDs.");
      return;
    }
    const reason = discordRoleAssignmentReason.trim();
    if (!reason || reason.length > 1000 || /[\x00-\x1f\x7f]/.test(reason)) {
      setError("Reason must contain 1–1,000 printable characters.");
      return;
    }
    const phrase = discordRoleAssignmentAction === "assign"
      ? "ASSIGN DISCORD ROLE" : "REVOKE DISCORD ROLE";
    if (discordRoleAssignmentConfirmation !== phrase) {
      setError(`Type ${phrase} to confirm this action.`);
      return;
    }
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await apiRequest<{
        job_id: number; status: string; action: string;
        target_user_id: string; role_id: string; queued: boolean;
      }>(base + "/discord-roles/assignments", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          target_user_id: target,
          role_id: role,
          action: discordRoleAssignmentAction,
          reason,
          confirmation: phrase
        })
      });
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setNotice(
        `Discord role ${result.role_id} ${result.action === "assign" ? "assignment" : "revocation"} `
        + `for member ${result.target_user_id} was queued as job #${result.job_id}. `
        + "The bot rechecks live membership, RBAC, Discord Manage Roles and role hierarchy before changing one role."
      );
      setDiscordRoleAssignmentTarget("");
      setDiscordRoleAssignmentRole("");
      setDiscordRoleAssignmentReason("");
      setDiscordRoleAssignmentConfirmation("");
      setLoaded(false);
    } catch (reason) {
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setError(reason instanceof Error ? reason.message : "Discord role change could not be queued.");
    } finally {
      if (isCurrentGuild(operationGuildId, operationGeneration)) setBusy(false);
    }
  }

  async function queueModerationAction(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const operationGuildId = guildId;
    const operationGeneration = guildGeneration.current;
    const target = moderationTargetId.trim();
    if (!/^[0-9]{1,19}$/.test(target) || BigInt(target || "0") > 9223372036854775807n) {
      setError("Enter a valid Discord member ID.");
      return;
    }
    const permission = {
      warn: canModerateWarn,
      timeout: canModerateTimeout,
      kick: canModerateKick,
      ban: canModerateBan,
      softban: canModerateSoftban
    }[moderationAction];
    if (!permission) {
      setError("You do not have permission for this moderation action.");
      return;
    }
    const duration = moderationAction === "timeout" ? Number(moderationDuration) : null;
    if (moderationAction === "timeout" && (
      !Number.isSafeInteger(duration) || duration === null || duration < 1 || duration > 2419200
    )) {
      setError("Timeout duration must be between 1 second and 28 days.");
      return;
    }
    if (
      !moderationReason.trim() || moderationReason.trim().length > 1000
      || /[\x00-\x1f\x7f]/.test(moderationReason.trim())
    ) {
      setError("Reason must contain 1–1,000 printable characters.");
      return;
    }
    if (moderationConfirmation !== "EXECUTE MODERATION") {
      setError("Type EXECUTE MODERATION to confirm this action.");
      return;
    }
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await apiRequest<{ job_id:number; status:string; action:string; target_user_id:string; queued:boolean }>(
        base + "/moderation/actions",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            target_user_id: target,
            action: moderationAction,
            reason: moderationReason.trim(),
            confirmation: moderationConfirmation,
            duration_seconds: duration
          })
        }
      );
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setNotice(
        `${result.action} for member ${result.target_user_id} was queued as job #${result.job_id}. `
        + "The bot will recheck live membership, role hierarchy, Discord permissions and Calypsa RBAC before execution."
      );
      setModerationTargetId("");
      setModerationReason("");
      setModerationConfirmation("");
      setLoaded(false);
    } catch (reason) {
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setError(reason instanceof Error ? reason.message : "Moderation action could not be queued.");
    } finally {
      if (isCurrentGuild(operationGuildId, operationGeneration)) setBusy(false);
    }
  }

  async function cancelJob(jobId: number) {
    const operationGuildId = guildId;
    const operationGeneration = guildGeneration.current;
    setBusy(true); setError(""); setNotice("");
    try {
      await apiRequest(base + "/scheduled-jobs/" + jobId, { method: "DELETE" });
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setNotice(`Scheduled job #${jobId} was cancelled.`);
      setLoaded(false);
    } catch (reason) {
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setError(reason instanceof Error ? reason.message : "Scheduled job could not be cancelled.");
    } finally {
      if (isCurrentGuild(operationGuildId, operationGeneration)) setBusy(false);
    }
  }

  async function reviewJob(jobId: number, approve: boolean) {
    const operationGuildId = guildId;
    const operationGeneration = guildGeneration.current;
    const decision = approve ? "approve" : "reject";
    if (!window.confirm(`Are you sure you want to ${decision} scheduled job #${jobId}?`)) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await apiRequest(base + "/scheduled-jobs/" + jobId + "/review", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ approve })
      });
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setNotice(`Scheduled job #${jobId} was ${approve ? "approved" : "rejected"}.`);
      setLoaded(false);
    } catch (reason) {
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setError(reason instanceof Error ? reason.message : "Schedule review failed.");
    } finally {
      if (isCurrentGuild(operationGuildId, operationGeneration)) setBusy(false);
    }
  }

  async function retryJob(jobId: number) {
    const operationGuildId = guildId;
    const operationGeneration = guildGeneration.current;
    if (!window.confirm("Retry this failed message? Only jobs that never crossed the Discord delivery boundary can be retried safely.")) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await apiRequest(base + "/scheduled-jobs/" + jobId + "/retry", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirmation: "I_CONFIRM_SAFE_RETRY" })
      });
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setNotice(`Scheduled job #${jobId} was re-queued.`);
      setLoaded(false);
    } catch (reason) {
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setError(reason instanceof Error ? reason.message : "Scheduled job retry failed.");
    } finally {
      if (isCurrentGuild(operationGuildId, operationGeneration)) setBusy(false);
    }
  }

  async function resolveJob(
    jobId: number,
    action: "sent" | "retry" | "applied" | "not_applied"
  ) {
    const operationGuildId = guildId;
    const operationGeneration = guildGeneration.current;
    const prompts = {
      sent: "Confirm that you inspected Discord and the scheduled message was delivered.",
      retry: "Retrying may post a duplicate message. Accept that duplicate-delivery risk?",
      applied: "Confirm that you inspected the affected resource and verified the action was applied.",
      not_applied: "Confirm that you inspected the affected resource and verified the action was not applied. This will queue the action again."
    };
    const confirmations = {
      sent: "I_VERIFIED_DELIVERY",
      retry: "I_ACCEPT_DUPLICATE_RISK",
      applied: "I_VERIFIED_ACTION_APPLIED",
      not_applied: "I_VERIFIED_ACTION_NOT_APPLIED"
    };
    if (!window.confirm(prompts[action])) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await apiRequest(base + "/scheduled-jobs/" + jobId + "/resolve", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action, confirmation: confirmations[action] })
      });
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      const outcome = {
        sent: "marked delivered",
        retry: "re-queued with duplicate risk accepted",
        applied: "marked as applied",
        not_applied: "re-queued after verifying the action was not applied"
      };
      setNotice(`Job #${jobId} was ${outcome[action]}.`);
      setLoaded(false);
    } catch (reason) {
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setError(reason instanceof Error ? reason.message : "Delivery outcome could not be resolved.");
    } finally {
      if (isCurrentGuild(operationGuildId, operationGeneration)) setBusy(false);
    }
  }


  async function loadCaseNotes() {
    const operationGuildId = guildId;
    const operationGeneration = guildGeneration.current;
    const caseNumber = Number(caseNumberInput);
    if (!Number.isSafeInteger(caseNumber) || caseNumber <= 0) {
      setError("Enter a valid positive moderation case number.");
      return;
    }
    setBusy(true); setError(""); setNotice("");
    try {
      const result = await apiRequest<{
        case_number: number;
        notes: { id: number; author_user_id: string; note: string; created_at: string | null }[];
      }>(base + `/moderation/cases/${caseNumber}/notes`);
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setCaseNotes(result.notes);
      setCaseNotesLoadedFor(caseNumber);
    } catch (reason) {
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setError(reason instanceof Error ? reason.message : "Case notes could not be loaded.");
    } finally {
      if (isCurrentGuild(operationGuildId, operationGeneration)) setBusy(false);
    }
  }

  async function addCaseNote(event: FormEvent<HTMLFormElement>) {
    const operationGuildId = guildId;
    const operationGeneration = guildGeneration.current;
    event.preventDefault();
    const caseNumber = Number(caseNumberInput);
    if (!Number.isSafeInteger(caseNumber) || caseNumber <= 0 || !caseNoteDraft.trim()) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await apiRequest(base + `/moderation/cases/${caseNumber}/notes`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ note: caseNoteDraft })
      });
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setNotice(`Private staff note added to case #${caseNumber}.`);
      setCaseNoteDraft("");
      if (canViewCaseNotes) {
        const result = await apiRequest<{
          case_number: number;
          notes: { id: number; author_user_id: string; note: string; created_at: string | null }[];
        }>(base + `/moderation/cases/${caseNumber}/notes`);
        if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
        setCaseNotes(result.notes);
        setCaseNotesLoadedFor(caseNumber);
      }
    } catch (reason) {
      if (!isCurrentGuild(operationGuildId, operationGeneration)) return;
      setError(reason instanceof Error ? reason.message : "Case note could not be saved.");
    } finally {
      if (isCurrentGuild(operationGuildId, operationGeneration)) setBusy(false);
    }
  }

  const canCreateSchedule = canSchedule || canRequestSchedule;
  const parsedMassbanTargets = massbanTargets.split(",").map(value => value.trim()).filter(Boolean);
  const massbanConfirmationPhrase = massbanBypassEnabled ? "EXECUTE MASSBAN" : "REQUEST MASSBAN";
  const canSubmitMassban = parsedMassbanTargets.length >= 1 && parsedMassbanTargets.length <= 5
    && new Set(parsedMassbanTargets).size === parsedMassbanTargets.length
    && massbanReason.trim().length > 0 && massbanConfirmation === massbanConfirmationPhrase;
  if (
    !canManageBackups && !canViewAutomation && !canViewMassban
    && !canViewCaseNoteTools && !canViewModerationActions && !canViewDiscordRoleCreate
  ) return null;

  return (
    <section className="operations-panel" aria-label="Server operations center">
      <div className="operations-heading">
        <div>
          <span className="panel-label">SERVER OPERATIONS</span>
          <h2>Operations center</h2>
          <p className="operations-summary">Backups, scheduled messages and controlled recovery tools in one place.</p>
        </div>
        <button type="button" className="secondary-button" aria-expanded={open}
          onClick={() => { if (open) setOpen(false); else { setLoaded(false); setOpen(true); } }}>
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
                        {canManageAutomation && job.status === "delivery_unknown" && job.job_type === "send_message" && (
                          <>
                            <button type="button" className="secondary-button" disabled={busy} onClick={() => void resolveJob(job.id, "sent")}>Mark delivered</button>
                            <button type="button" className="danger-button" disabled={busy} onClick={() => void resolveJob(job.id, "retry")}>Retry (duplicate risk)</button>
                          </>
                        )}
                        {canManageAutomation && job.status === "delivery_unknown" && job.job_type !== "send_message" && (
                          <>
                            <button type="button" className="secondary-button" disabled={busy} onClick={() => void resolveJob(job.id, "applied")}>Mark applied</button>
                            <button type="button" className="danger-button" disabled={busy} onClick={() => void resolveJob(job.id, "not_applied")}>Retry (verified not applied)</button>
                          </>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
              ) : loaded && <p className="empty-state" role="status">No scheduled jobs are available for this account.</p>}
            </section>
          )}
          {canViewDiscordRoleCreate && (
            <section className="operations-subpanel" aria-label="Discord role creation">
              <div className="operations-subheading">
                <div>
                  <h3>Create a Discord role</h3>
                  <p>Creates a safe default role only. Permission bitfields, role position, hoist and mentionability are not editable here; role deletion and role permission/position editing remain bot-side workflows.</p>
                </div>
                <span className="guild-count">NO PERMISSIONS</span>
              </div>
              <form className="operations-form" onSubmit={event => void queueDiscordRoleCreate(event)}>
                <label>
                  <span>Discord role name</span>
                  <input value={discordRoleName} maxLength={100}
                    onChange={event => setDiscordRoleName(event.target.value)} required />
                </label>
                <label>
                  <span>Role colour</span>
                  <input type="color" aria-label="Discord role colour" value={discordRoleColor}
                    onChange={event => setDiscordRoleColor(event.target.value)} />
                </label>
                <label className="operations-wide">
                  <span>Type CREATE DISCORD ROLE to confirm</span>
                  <input value={discordRoleConfirmation} autoComplete="off"
                    onChange={event => setDiscordRoleConfirmation(event.target.value)} required />
                </label>
                <button type="submit" className="secondary-button"
                  disabled={busy || !discordRoleName.trim() || discordRoleConfirmation !== "CREATE DISCORD ROLE"}>
                  {busy ? "Queueing…" : "Queue Discord role creation"}
                </button>
              </form>
            </section>
          )}
          {canViewDiscordRoleCreate && (
            <section className="operations-subpanel" aria-label="Discord member role assignment">
              <div className="operations-subheading">
                <div>
                  <h3>Assign or revoke a Discord role</h3>
                  <p>Queues one member-role change. Calypsa rechecks the operator, target, bot permissions, current role and hierarchy before applying it. Ambiguous Discord outcomes are held for inspection rather than replayed.</p>
                </div>
                <span className="guild-count">ONE MEMBER · ONE ROLE</span>
              </div>
              <form className="operations-form" onSubmit={event => void queueDiscordRoleAssignment(event)}>
                <label>
                  <span>Target Discord member ID</span>
                  <input inputMode="numeric" maxLength={19} value={discordRoleAssignmentTarget}
                    onChange={event => setDiscordRoleAssignmentTarget(event.target.value)}
                    placeholder="Discord user ID" required />
                </label>
                <label>
                  <span>Find a role</span>
                  <input type="search" value={discordRoleSearch}
                    onChange={event => setDiscordRoleSearch(event.target.value)}
                    placeholder="Search role names" aria-label="Search Discord roles" />
                </label>
                <label>
                  <span>Discord role</span>
                  <select aria-label="Discord role" value={discordRoleAssignmentRole}
                    onChange={event => setDiscordRoleAssignmentRole(event.target.value)} required
                    disabled={discordRoleCatalogLoading || discordRoleCatalog.length === 0}>
                    <option value="">Select a manageable role</option>
                    {discordRoleCatalog
                      .filter(role => role.name.toLocaleLowerCase().includes(discordRoleSearch.trim().toLocaleLowerCase()))
                      .map(role => (
                        <option key={role.id} value={role.id}>
                          {role.name} · Color #{role.color.toString(16).padStart(6, "0").toUpperCase()} · Position {role.position}
                        </option>
                      ))}
                  </select>
                  {discordRoleCatalogLoading && <small role="status">Loading manageable Discord roles…</small>}
                  {!discordRoleCatalogLoading && discordRoleCatalogError
                    && <small role="alert">{discordRoleCatalogError}</small>}
                  {!discordRoleCatalogLoading && !discordRoleCatalogError && discordRoleCatalog.length === 0
                    && <small>No manageable roles are available to this bot.</small>}
                  {!discordRoleCatalogLoading && !discordRoleCatalogError && discordRoleCatalog.length > 0
                    && !discordRoleCatalog.some(role => role.name.toLocaleLowerCase().includes(discordRoleSearch.trim().toLocaleLowerCase()))
                    && <small>No roles match this search.</small>}
                </label>
                <label>
                  <span>Action</span>
                  <select aria-label="Discord role change action" value={discordRoleAssignmentAction}
                    onChange={event => {
                      setDiscordRoleAssignmentAction(event.target.value as typeof discordRoleAssignmentAction);
                      setDiscordRoleAssignmentConfirmation("");
                    }}>
                    <option value="assign">Assign role</option>
                    <option value="revoke">Revoke role</option>
                  </select>
                </label>
                <label className="operations-wide">
                  <span>Reason (1–1,000 characters)</span>
                  <textarea maxLength={1000} rows={2} value={discordRoleAssignmentReason}
                    onChange={event => setDiscordRoleAssignmentReason(event.target.value)} required />
                </label>
                <label className="operations-wide">
                  <span>Type {discordRoleAssignmentAction === "assign" ? "ASSIGN DISCORD ROLE" : "REVOKE DISCORD ROLE"} to confirm</span>
                  <input value={discordRoleAssignmentConfirmation} autoComplete="off"
                    onChange={event => setDiscordRoleAssignmentConfirmation(event.target.value)} required />
                </label>
                <button type="submit" className="danger-button"
                  disabled={busy || !discordRoleAssignmentTarget.trim() || !discordRoleAssignmentRole.trim()
                    || !discordRoleAssignmentReason.trim()
                    || discordRoleAssignmentConfirmation !== (discordRoleAssignmentAction === "assign" ? "ASSIGN DISCORD ROLE" : "REVOKE DISCORD ROLE")}>
                  {busy ? "Queueing…" : "Queue Discord role change"}
                </button>
              </form>
            </section>
          )}
          {canViewModerationActions && (
            <section className="operations-subpanel" aria-label="Live member moderation">
              <div className="operations-subheading">
                <div>
                  <h3>Live member moderation</h3>
                  <p>Queue one member action through the durable bot worker. The bot revalidates membership, hierarchy, Discord permissions, exemptions and Calypsa RBAC immediately before execution.</p>
                </div>
                <span className="guild-count">SINGLE MEMBER</span>
              </div>
              <form className="operations-form" onSubmit={event => void queueModerationAction(event)}>
                <label>
                  <span>Target Discord member ID</span>
                  <input inputMode="numeric" maxLength={19} value={moderationTargetId}
                    onChange={event => setModerationTargetId(event.target.value)} placeholder="Discord user ID" required />
                </label>
                <label>
                  <span>Action</span>
                  <select aria-label="Moderation action" value={moderationAction}
                    onChange={event => {
                      setModerationAction(event.target.value as typeof moderationAction);
                      setModerationConfirmation("");
                    }}>
                    {canModerateWarn && <option value="warn">Warn</option>}
                    {canModerateTimeout && <option value="timeout">Timeout</option>}
                    {canModerateKick && <option value="kick">Kick</option>}
                    {canModerateBan && <option value="ban">Ban</option>}
                    {canModerateSoftban && <option value="softban">Softban</option>}
                  </select>
                </label>
                {moderationAction === "timeout" && canModerateTimeout && (
                  <label>
                    <span>Timeout duration in seconds (1–2,419,200)</span>
                    <input type="number" min={1} max={2419200} step={1}
                      value={moderationDuration} onChange={event => setModerationDuration(event.target.value)} required />
                  </label>
                )}
                <label className="operations-wide">
                  <span>Public moderation reason (1–1,000 characters)</span>
                  <textarea maxLength={1000} rows={3} value={moderationReason}
                    onChange={event => setModerationReason(event.target.value)} required />
                </label>
                <label className="operations-wide">
                  <span>Type EXECUTE MODERATION to queue this action</span>
                  <input value={moderationConfirmation} autoComplete="off"
                    onChange={event => setModerationConfirmation(event.target.value)} required />
                </label>
                <button type="submit" className="danger-button"
                  disabled={busy || !moderationTargetId.trim() || !moderationReason.trim() || moderationConfirmation !== "EXECUTE MODERATION"}>
                  {busy ? "Queueing…" : "Queue moderation action"}
                </button>
              </form>
            </section>
          )}
          {canViewMassban && (
            <section className="operations-subpanel" aria-label="Massban approvals">
              <div className="operations-subheading">
                <div>
                  <h3>Massban approvals</h3>
                  <p>{canBypassMassban
                    ? "Submit for independent review, or explicitly bypass approval when authorized. The bot rechecks permissions before execution."
                    : "Submit a batch of up to five members for independent staff review. The requester cannot approve their own request."}</p>
                </div>
                <span className="guild-count">{massbanRequests.length} RECENT REQUESTS</span>
              </div>
              {canRequestMassban && (
                <form className="operations-form" onSubmit={async event => {
                  event.preventDefault();
                  if (!canSubmitMassban) return;
                  setBusy(true); setError(""); setNotice("");
                  try {
                    const result = await apiRequest<{ request_id: number; message: string }>(
                      base + "/massban-requests",
                      {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({
                          target_user_ids: parsedMassbanTargets,
                          reason: massbanReason,
                          confirmation: massbanConfirmation
                        })
                      }
                    );
                    setNotice(result.message);
                    setMassbanTargets("");
                    setMassbanReason("");
                    setMassbanConfirmation("");
                    setMassbanBypassEnabled(false);
                    setLoaded(false);
                  } catch (reason) {
                    setError(reason instanceof Error ? reason.message : "Massban request could not be submitted.");
                  } finally {
                    setBusy(false);
                  }
                }}>
                  <label className="operations-wide"><span>Member IDs (comma-separated, 1–5)</span>
                    <input value={massbanTargets} onChange={event => setMassbanTargets(event.target.value)}
                      placeholder="123456789012345678, 234567890123456789" required />
                  </label>
                  <label className="operations-wide"><span>Reason</span>
                    <textarea maxLength={1000} rows={2} value={massbanReason}
                      onChange={event => setMassbanReason(event.target.value)} required />
                  </label>
                  {canBypassMassban && (
                    <label className="operations-wide">
                      <input type="checkbox" checked={massbanBypassEnabled}
                        onChange={event => { setMassbanBypassEnabled(event.target.checked); setMassbanConfirmation(""); }} />
                      <span>Bypass independent approval and queue immediate execution (requires moderation.massban.bypass_approval).</span>
                    </label>
                  )}
                  <label className="operations-wide">
                    <span>Type {massbanConfirmationPhrase} to {massbanBypassEnabled ? "queue execution" : "submit"}</span>
                    <input value={massbanConfirmation} onChange={event => setMassbanConfirmation(event.target.value)}
                      autoComplete="off" required />
                  </label>
                  <button type="submit" className="danger-button" disabled={busy || !canSubmitMassban}>
                    {busy ? "Submitting…" : massbanBypassEnabled ? "Queue immediate execution" : "Submit for independent approval"}
                  </button>
                </form>
              )}
              {massbanRequests.length ? (
                <ul className="operations-list" aria-label="Massban requests">
                  {massbanRequests.map(item => (
                    <li key={item.id}>
                      <div>
                        <strong>Request #{item.id} · {item.status.replaceAll("_", " ")}</strong>
                        <span>Requester {item.requester_id} · {item.target_count} target(s) · Expires {formatDate(item.expires_at)}</span>
                        <span>Targets: {item.target_user_ids.join(", ")}</span>
                        <p>{item.reason}</p>
                        {item.reviewer_id && <small>Reviewer: {item.reviewer_id}{item.review_note ? ` · ${item.review_note}` : ""}</small>}
                        {item.results.map(result => (
                          <small key={result.target_id} className={result.status === "completed" ? "operation-good" : "operation-bad"}>
                            {result.target_id}: {result.status}{result.case_number ? ` · Case #${result.case_number}` : ""}{result.message ? ` · ${result.message}` : ""}
                          </small>
                        ))}
                      </div>
                      {item.can_review && item.status === "pending_approval" && (
                        <div className="operation-actions">
                          <button type="button" className="secondary-button" disabled={busy || !canExecuteMassban}
                            title={!canExecuteMassban ? "Approval execution also requires moderation.ban." : undefined}
                            onClick={async () => {
                              if (!window.confirm(`Approve and execute massban request #${item.id} for ${item.target_count} member(s)?`)) return;
                              setBusy(true); setError(""); setNotice("");
                              try {
                                const result = await apiRequest<{ message: string }>(
                                  base + `/massban-requests/${item.id}/review`,
                                  { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ approve: true }) }
                                );
                                setNotice(result.message);
                                setLoaded(false);
                              } catch (reason) {
                                setError(reason instanceof Error ? reason.message : "Massban approval failed.");
                              } finally {
                                setBusy(false);
                              }
                            }}>Approve & execute</button>
                          <button type="button" className="danger-button" disabled={busy}
                            onClick={async () => {
                              if (!window.confirm(`Reject massban request #${item.id}?`)) return;
                              setBusy(true); setError(""); setNotice("");
                              try {
                                await apiRequest(base + `/massban-requests/${item.id}/review`, {
                                  method: "POST", headers: { "Content-Type": "application/json" },
                                  body: JSON.stringify({ approve: false })
                                });
                                setNotice(`Massban request #${item.id} rejected.`);
                                setLoaded(false);
                              } catch (reason) {
                                setError(reason instanceof Error ? reason.message : "Massban rejection failed.");
                              } finally {
                                setBusy(false);
                              }
                            }}>Reject</button>
                        </div>
                      )}
                    </li>
                  ))}
                </ul>
              ) : loaded && <p className="empty-state" role="status">No massban requests are available to this account.</p>}
            </section>
          )}

          {canViewCaseNoteTools && (
            <section className="operations-subpanel" aria-label="Moderation case staff notes">
              <div className="operations-subheading">
                <div>
                  <h3>Private case notes</h3>
                  <p>Staff-only notes are stored against a moderation case and never added to the public reason.</p>
                </div>
                <span className="guild-count">CASE NOTES</span>
              </div>
              <div className="operations-form">
                <label><span>Case number</span>
                  <input inputMode="numeric" value={caseNumberInput}
                    onChange={event => { setCaseNumberInput(event.target.value); setCaseNotesLoadedFor(null); }}
                    placeholder="e.g. 42" />
                </label>
                {canViewCaseNotes && (
                  <div className="operation-actions">
                    <button type="button" className="secondary-button" disabled={busy || !caseNumberInput.trim()}
                      onClick={() => void loadCaseNotes()}>Load notes</button>
                  </div>
                )}
              </div>
              {canAddCaseNotes && (
                <form className="operations-form" onSubmit={event => void addCaseNote(event)}>
                  <label className="operations-wide"><span>New private note (1–1,000 characters)</span>
                    <textarea maxLength={1000} rows={3} value={caseNoteDraft}
                      onChange={event => setCaseNoteDraft(event.target.value)} required />
                  </label>
                  <button type="submit" className="secondary-button"
                    disabled={busy || !caseNumberInput.trim() || !caseNoteDraft.trim()}>
                    Add private note
                  </button>
                </form>
              )}
              {canViewCaseNotes && caseNotesLoadedFor !== null && (
                caseNotes.length ? (
                  <ul className="operations-list" aria-label={`Notes for case ${caseNotesLoadedFor}`}>
                    {caseNotes.map(note => (
                      <li key={note.id}>
                        <div>
                          <strong>Staff note · {formatDate(note.created_at)}</strong>
                          <span>Author {note.author_user_id}</span>
                          <p>{note.note}</p>
                        </div>
                      </li>
                    ))}
                  </ul>
                ) : <p className="empty-state" role="status">No private notes exist for case #{caseNotesLoadedFor}.</p>
              )}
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
