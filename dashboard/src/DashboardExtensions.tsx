import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { validateRolePanelOptions } from "./rolePanelValidation";

type Props = { guildId: string };

type Capabilities = {
  community: boolean; community_suggest: boolean; community_report: boolean; community_poll: boolean;
  roles: boolean; security: boolean; audit_view: boolean; audit_manage: boolean; voice: boolean;
  warning_policy: boolean; mute_role: boolean; blacklist: boolean; allowlist: boolean;
  channel_lock: boolean; channel_unlock: boolean; channel_slowmode: boolean; channel_purge: boolean;
  channel_lockdown: boolean;
};

type CommunityData = {
  settings: {
    suggestion_channel_id: string | null; report_channel_id: string | null;
    welcome_channel_id: string | null; welcome_message: string | null; welcome_dm_message: string | null;
    welcome_include_bots: boolean; leave_channel_id: string | null; leave_message: string | null;
    boost_channel_id: string | null; boost_message: string | null;
  };
  suggestions: { id:number; author_id:string; content:string; status:string; created_at:string|null; reviewed_by:string|null }[];
  reports: { id:number; reporter_id:string; target_id:string; reason:string; status:string; created_at:string|null }[];
  polls: { id:number; question:string; options:string[]; ends_at:string|null }[];
  giveaways: { id:number; prize:string; entrants:number; winners:string[]; ends_at:string|null; ended_at:string|null }[];
  tickets: { id:number; channel_id:string; opener_id:string; status:string; has_transcript:boolean }[];
  ticket_panels?: { id:number; channel_id:string; message_id:string; created_by:string; is_active:boolean; created_at:string|null }[];
  ticket_settings?: {
    category_id:string|null; staff_role_id:string|null; transcript_channel_id:string|null;
    updated_by:string|null; updated_at:string|null;
  };
  ticket_summary?: {
    open_tickets:number; closed_tickets:number; other_tickets:number;
    active_panels:number; inactive_panels:number;
  };
  afk: { user_id:string; reason:string; since:string|null }[];
  invites?: { member_id:string; inviter_id:string|null; invite_code:string|null; source:string; joined_at:string|null; account_created_at:string|null; account_age_days_at_join:number|null; new_account_at_join:boolean }[];
  invite_leaderboard?: { inviter_id:string; invite_count:number }[];
};

type TicketPanelStatus = "all" | "active" | "inactive";
type TicketInventoryStatus = "all" | "open" | "closed" | "other";
type TicketInventoryItem = {
  id:number; channel_id:string; opener_id:string; status:string; closed_by:string|null;
  created_at:string|null; closed_at:string|null; has_transcript:boolean;
};
type TicketInventoryPageData = {
  items:TicketInventoryItem[]; limit:number; page:number; status:TicketInventoryStatus;
  member_id:string|null; has_more:boolean;
};
type TicketPanelPageData = {
  items: NonNullable<CommunityData["ticket_panels"]>;
  limit: number;
  page: number;
  status: TicketPanelStatus;
  has_more: boolean;
};

type SocialData = {
  counters:{id:number; channel_id:string; metric:string; label_format:string; enabled:boolean}[];
  custom_commands:{id:number; trigger:string; response:string; cooldown_seconds:number; enabled:boolean}[];
  starboard:{enabled:boolean; channel_id:string|null; emoji:string; threshold:number}|null;
  sticky:{id:number; channel_id:string; content:string; message_id:string|null; enabled:boolean}[];
};

type ChannelCatalogData = { channels:{id:string; name:string; type:number; parent_id:string|null; position:number}[] };
type RoleCatalogData = { roles:{id:string; name:string; position:number; color:number}[] };
type RoleChannelData = { channels:{id:string; name:string; type:number; parent_id:string|null; position:number}[] };
type RoleOptionDraft = { emoji:string; label:string; role_id:string };

type RoleData = {
  autorole: string | null;
  persistent_roles?: { enabled:boolean; snapshot_count:number };
  reaction_roles: { id:number; channel_id:string; message_id:string; emoji:string; role_id:string }[];
  reaction_panels: {
    message_id:string; channel_id:string; panel_type:"reaction"|"buttons"|"select";
    selection_mode:"multi"|"unique"; options:{emoji:string; role_id:string}[]; created_at:string|null;
  }[];
  reaction_role_conflicts?: {
    legacy_mapping_id:number; message_id:string; channel_id:string; emoji:string;
    legacy_role_id:string; panel_role_id:string;
  }[];
  temporary_roles: { id:number; user_id:string; role_id:string; expires_at:string|null }[];
  persisted_roles: { id:number; user_id:string; role_id:string; created_by:string|null; created_at:string|null }[];
};

type RecoveryData = {
  snapshots: { id:number; structure_type:string; structure_id:string; status:string; created_at:string|null; name:string }[];
};

type AuditStatistics = {
  statuses: Record<string, number>;
  failures: Record<string, number>;
  attempts: Record<string, number>;
  total: number;
  failure_rate_percent: number;
  pending_age_seconds: number | null;
  processing_age_seconds: number | null;
  alerts: string[];
};

type AuditNotificationDiagnostics = {
  outbox_id:number; channel_id:string; status:string; attempts:number;
  failure_category:string|null; created_at:string|null; available_at:string|null; delivered_at:string|null;
  history:{id:number; attempt_number:number; outcome:string; failure_category:string|null;
    retry_delay_seconds:number|null; started_at:string|null; finished_at:string|null}[];
};

type AuditData = {
  settings: {
    log_channel_id:string|null; enabled:boolean; retention_days:number;
    reliability_alerts_enabled:boolean; reliability_cooldown_seconds:number;
    reliability_reservation:{state:string; age_seconds:number|null; lease_seconds:number};
  };
  stats: AuditStatistics;
  failed: { id:number; channel_id:string; status:string; attempts:number; failure:string|null; created_at:string|null; available_at:string|null }[];
};

const AUDIT_FAILURE_CATEGORIES = new Set([
  "forbidden", "not_found", "timeout", "unexpected_error", "invalid_channel",
  "invalid_payload", "unknown_outcome", "stale_lease_recovered", "manual_retry", "rate_limited", "http_unknown",
]);
const AUDIT_OUTBOX_STATUSES = new Set(["pending", "processing", "failed", "delivered"]);
const AUDIT_ATTEMPT_OUTCOMES = new Set(["processing", "delivered", "retry_scheduled", "failed", "interrupted"]);

function safeAuditFailureCategory(value: unknown): string {
  if (typeof value !== "string") return "unknown";
  const category = value.trim().toLowerCase();
  if (AUDIT_FAILURE_CATEGORIES.has(category)) return category;
  const match = /^http_(\d{3})(_retry_exhausted)?$/.exec(category);
  if (!match) return "unknown";
  const status = Number(match[1]);
  return status >= 100 && status <= 599 ? `http_${status}${match[2] ?? ""}` : "unknown";
}

function safeAuditLabel(value: unknown, allowed: Set<string>): string {
  if (typeof value !== "string") return "unknown";
  const normalized = value.trim().toLowerCase();
  return allowed.has(normalized) ? normalized : "unknown";
}

function normalizeAuditCounts(
  value: Record<string, number>,
  normalize: (label: unknown) => string,
): Record<string, number> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("Audit statistics map is invalid.");
  }
  const result: Record<string, number> = {};
  for (const [key, count] of Object.entries(value)) {
    if (typeof count !== "number" || !Number.isSafeInteger(count) || count < 0) {
      throw new Error("Audit statistics count is invalid.");
    }
    const label = normalize(key);
    result[label] = (result[label] ?? 0) + count;
  }
  return result;
}

function normalizeAuditData(value: AuditData | null): AuditData | null {
  if (!value) return null;
  return {
    ...value,
    stats: {
      ...value.stats,
      statuses: normalizeAuditCounts(value.stats.statuses, key => safeAuditLabel(key, AUDIT_OUTBOX_STATUSES)),
      failures: normalizeAuditCounts(value.stats.failures, safeAuditFailureCategory),
      attempts: normalizeAuditCounts(value.stats.attempts, key => safeAuditLabel(key, AUDIT_ATTEMPT_OUTCOMES)),
    },
    failed: (Array.isArray(value.failed) ? value.failed : []).map(item => ({
      ...item,
      status: safeAuditLabel(item.status, AUDIT_OUTBOX_STATUSES),
      failure: item.failure === null ? null : safeAuditFailureCategory(item.failure),
    })),
  };
}

function normalizeAuditNotificationDiagnostics(value: AuditNotificationDiagnostics): AuditNotificationDiagnostics {
  return {
    ...value,
    status: safeAuditLabel(value.status, AUDIT_OUTBOX_STATUSES),
    failure_category: value.failure_category === null ? null : safeAuditFailureCategory(value.failure_category),
    history: (Array.isArray(value.history) ? value.history : []).map(attempt => ({
      ...attempt,
      outcome: safeAuditLabel(attempt.outcome, AUDIT_ATTEMPT_OUTCOMES),
      failure_category: attempt.failure_category === null ? null : safeAuditFailureCategory(attempt.failure_category),
    })),
  };
}

type QuarantineData = {
  settings:{role_id:string|null; min_age_days:number|null; enabled:boolean};
  records:{id:number; user_id:string; role_id:string; status:string; created_at:string|null}[];
};
type ModerationPolicies = {
  warning_policy:{enabled:boolean; threshold:number; window_days:number; timeout_minutes:number};
  mute_role_id:string|null;
  blacklist:{id:number; user_id:string; reason:string; added_by:string; created_at:string|null}[];
};
type AllowlistData = {
  members:{id:number; user_id:string; reason:string; created_by:string; created_at:string|null}[];
};

type VoiceRuntime = Record<string, string | boolean>;
type ModStats = { rows:{moderator_user_id:string; action:string; count:number; last_action_at:string|null}[] };

const MAX_SAFE_READ_ATTEMPTS = 3;
const TRANSIENT_READ_STATUSES = new Set([502, 503, 504]);

function retryDelay(attempt: number): Promise<void> {
  return new Promise(resolve => setTimeout(resolve, 150 * (attempt + 1)));
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const method = (init?.method ?? "GET").toUpperCase();
  const safeToRetry = method === "GET" || method === "HEAD";
  const maxAttempts = safeToRetry ? MAX_SAFE_READ_ATTEMPTS : 1;

  for (let attempt = 0; attempt < maxAttempts; attempt += 1) {
    let response: Response;
    try {
      response = await fetch(url, { credentials: "same-origin", ...init });
    } catch (reason) {
      if (safeToRetry && attempt + 1 < maxAttempts && reason instanceof TypeError) {
        await retryDelay(attempt);
        continue;
      }
      throw reason;
    }

    if (!response.ok) {
      const retryable = safeToRetry
        && attempt + 1 < maxAttempts
        && TRANSIENT_READ_STATUSES.has(response.status)
        && !response.headers.has("Retry-After");
      if (retryable) {
        await retryDelay(attempt);
        continue;
      }

      let message = "Dashboard operation failed.";
      try {
        const body = await response.json() as { detail?: unknown };
        if (typeof body.detail === "string") message = body.detail;
      } catch {}
      throw new Error(message);
    }
    return await response.json() as T;
  }

  throw new Error("Dashboard request could not be completed.");
}

function date(value: string | null): string {
  if (!value) return "Unknown";
  const d = new Date(value);
  return Number.isFinite(d.getTime()) ? d.toLocaleString() : "Unknown";
}

function duration(seconds: number | null): string {
  if (seconds === null || !Number.isFinite(seconds)) return "none";
  const total = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const remainder = total % 60;
  if (hours) return minutes ? `${hours}h ${minutes}m` : `${hours}h`;
  if (minutes) return `${minutes}m ${remainder}s`;
  return `${remainder}s`;
}

function discordMessageUrl(guildId: string, channelId: string, messageId: string): string | null {
  const snowflakePattern = /^[1-9]\d{0,18}$/;
  if (![guildId, channelId, messageId].every(value => snowflakePattern.test(value))) return null;
  return `https://discord.com/channels/${guildId}/${channelId}/${messageId}`;
}

export default function DashboardExtensions({ guildId }: Props) {
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [open, setOpen] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [loadedGuildId, setLoadedGuildId] = useState<string | null>(null);
  const activeGuildIdRef = useRef(guildId);
  const refreshVersionRef = useRef(0);
  const ticketPanelRequestVersionRef = useRef(0);
  const ticketRequestVersionRef = useRef(0);
  const isLoadedForCurrentGuild = loaded && loadedGuildId === guildId;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [community, setCommunity] = useState<CommunityData | null>(null);
  const [ticketPanelRows, setTicketPanelRows] = useState<NonNullable<CommunityData["ticket_panels"]>>([]);
  const [ticketRows, setTicketRows] = useState<TicketInventoryItem[]>([]);
  const [ticketPage, setTicketPage] = useState(1);
  const [ticketStatus, setTicketStatus] = useState<TicketInventoryStatus>("all");
  const [ticketMemberInput, setTicketMemberInput] = useState("");
  const [ticketMemberFilter, setTicketMemberFilter] = useState("");
  const [ticketHasMore, setTicketHasMore] = useState(false);
  const [ticketLoading, setTicketLoading] = useState(false);
  const [ticketError, setTicketError] = useState("");
  const [ticketPanelChannel, setTicketPanelChannel] = useState("");
  const [ticketPanelPage, setTicketPanelPage] = useState(1);
  const [ticketPanelStatus, setTicketPanelStatus] = useState<TicketPanelStatus>("all");
  const [ticketPanelHasMore, setTicketPanelHasMore] = useState(false);
  const [ticketPanelLoading, setTicketPanelLoading] = useState(false);
  const [ticketPanelError, setTicketPanelError] = useState("");
  const [social, setSocial] = useState<SocialData | null>(null);
  const [modStats, setModStats] = useState<ModStats | null>(null);
  const [jobs, setJobs] = useState<{id:number; job_type:string; status:string; run_at:string|null; last_error:string|null; attempts:number; max_attempts:number}[]>([]);
  const [roles, setRoles] = useState<RoleData | null>(null);
  const [roleCatalog, setRoleCatalog] = useState<RoleCatalogData["roles"]>([]);
  const [roleChannels, setRoleChannels] = useState<RoleChannelData["channels"]>([]);
  const [managementChannels, setManagementChannels] = useState<ChannelCatalogData["channels"]>([]);
  const [channelTarget, setChannelTarget] = useState("");
  const [slowmodeTarget, setSlowmodeTarget] = useState("");
  const [slowmodeSeconds, setSlowmodeSeconds] = useState("5");
  const [purgeTarget, setPurgeTarget] = useState("");
  const [purgeAmount, setPurgeAmount] = useState("10");
  const [purgeConfirmation, setPurgeConfirmation] = useState("");
  const [lockdownSlowSeconds, setLockdownSlowSeconds] = useState("5");
  const [lockdownFullConfirmation, setLockdownFullConfirmation] = useState("");
  const [recovery, setRecovery] = useState<RecoveryData | null>(null);
  const [audit, setAudit] = useState<AuditData | null>(null);
  const [auditDiagnosticsOpenId, setAuditDiagnosticsOpenId] = useState<number | null>(null);
  const [auditDiagnosticsById, setAuditDiagnosticsById] = useState<Record<number, AuditNotificationDiagnostics>>({});
  const [auditDiagnosticsLoadingId, setAuditDiagnosticsLoadingId] = useState<number | null>(null);
  const [auditDiagnosticsError, setAuditDiagnosticsError] = useState("");
  const [quarantine, setQuarantine] = useState<QuarantineData | null>(null);
  const [moderationPolicies, setModerationPolicies] = useState<ModerationPolicies | null>(null);
  const [allowlist, setAllowlist] = useState<AllowlistData | null>(null);
  const [voiceRuntime, setVoiceRuntime] = useState<VoiceRuntime | null>(null);

  const [suggestionChannel, setSuggestionChannel] = useState("");
  const [reportChannel, setReportChannel] = useState("");
  const [welcomeChannel, setWelcomeChannel] = useState("");
  const [welcomeMessage, setWelcomeMessage] = useState("");
  const [welcomeDmMessage, setWelcomeDmMessage] = useState("");
  const [welcomeIncludeBots, setWelcomeIncludeBots] = useState(false);
  const [leaveChannel, setLeaveChannel] = useState("");
  const [leaveMessage, setLeaveMessage] = useState("");
  const [boostChannel, setBoostChannel] = useState("");
  const [boostMessage, setBoostMessage] = useState("");
  const [autoroleRole, setAutoroleRole] = useState("");
  const [persistentRolesEnabled, setPersistentRolesEnabled] = useState(false);
  const [pollChannel, setPollChannel] = useState("");
  const [pollQuestion, setPollQuestion] = useState("");
  const [pollOptions, setPollOptions] = useState("Yes|No");
  const [pollDuration, setPollDuration] = useState("3600");
  const [giveawayChannel, setGiveawayChannel] = useState("");
  const [giveawayPrize, setGiveawayPrize] = useState("");
  const [giveawayWinners, setGiveawayWinners] = useState("1");
  const [giveawayDuration, setGiveawayDuration] = useState("86400");
  const [reactionPanelChannel, setReactionPanelChannel] = useState("");
  const [reactionPanelType, setReactionPanelType] = useState<"reaction"|"buttons"|"select">("reaction");
  const [reactionPanelMode, setReactionPanelMode] = useState<"multi"|"unique">("multi");
  const [reactionPanelTitle, setReactionPanelTitle] = useState("Choose your roles");
  const [reactionPanelDescription, setReactionPanelDescription] = useState("Pick the roles that match your interests.");
  const [reactionPanelOptions, setReactionPanelOptions] = useState<RoleOptionDraft[]>([{emoji:"",label:"",role_id:""}]);
  const [rolePanelValidationError, setRolePanelValidationError] = useState("");
  const [tempUser, setTempUser] = useState("");
  const [tempRole, setTempRole] = useState("");
  const [tempDuration, setTempDuration] = useState("3600");
  const [persistUser, setPersistUser] = useState("");
  const [persistRole, setPersistRole] = useState("");

  const [recoveryPreview, setRecoveryPreview] = useState<Record<string, unknown> | null>(null);
  const [recoveryToken, setRecoveryToken] = useState("");
  const [recoveryReason, setRecoveryReason] = useState("Dashboard structure recovery");
  const [recoveryConfirm, setRecoveryConfirm] = useState("");
  const [quarantineRole, setQuarantineRole] = useState("");
  const [quarantineAge, setQuarantineAge] = useState("7");
  const [voiceChannel, setVoiceChannel] = useState("");
  const [policyThreshold, setPolicyThreshold] = useState("3");
  const [policyWindow, setPolicyWindow] = useState("30");
  const [policyTimeout, setPolicyTimeout] = useState("60");
  const [muteRoleId, setMuteRoleId] = useState("");
  const [blacklistUser, setBlacklistUser] = useState("");
  const [blacklistReason, setBlacklistReason] = useState("");
  const [allowlistUser, setAllowlistUser] = useState("");
  const [allowlistReason, setAllowlistReason] = useState("");
  const [retentionDays, setRetentionDays] = useState("365");
  const [auditChannel, setAuditChannel] = useState("");
  const [reliabilityAlertsEnabled, setReliabilityAlertsEnabled] = useState(false);
  const [reliabilityCooldownSeconds, setReliabilityCooldownSeconds] = useState("900");
  const [ticketCategory, setTicketCategory] = useState("");
  const [ticketStaffRole, setTicketStaffRole] = useState("");
  const [ticketTranscriptChannel, setTicketTranscriptChannel] = useState("");
  const [socialCounterChannel, setSocialCounterChannel] = useState("");
  const [socialCounterMetric, setSocialCounterMetric] = useState("members");
  const [socialCounterLabel, setSocialCounterLabel] = useState("{metric}: {value}");
  const [socialCustomTrigger, setSocialCustomTrigger] = useState("");
  const [socialCustomResponse, setSocialCustomResponse] = useState("");
  const [socialCustomCooldown, setSocialCustomCooldown] = useState("0");
  const [starboardEnabled, setStarboardEnabled] = useState(false);
  const [starboardChannel, setStarboardChannel] = useState("");
  const [starboardThreshold, setStarboardThreshold] = useState("3");
  const [starboardEmoji, setStarboardEmoji] = useState("⭐");
  const [stickyChannel, setStickyChannel] = useState("");
  const [stickyContent, setStickyContent] = useState("");

  const base = "/api/v1/guilds/" + encodeURIComponent(guildId);

  async function refresh() {
    const requestedGuildId = guildId;
    const guildChanged = loadedGuildId !== requestedGuildId;
    const refreshVersion = ++refreshVersionRef.current;
    ticketPanelRequestVersionRef.current += 1;
    ticketRequestVersionRef.current += 1;
    setTicketPanelLoading(false);
    setTicketPanelError("");
    setTicketLoading(false);
    setTicketError("");
    const requestBase = "/api/v1/guilds/" + encodeURIComponent(requestedGuildId);
    const isCurrentRequest = () => (
      activeGuildIdRef.current === requestedGuildId && refreshVersionRef.current === refreshVersion
    );
    setBusy(true); setError("");
    setAuditDiagnosticsOpenId(null);
    setAuditDiagnosticsById({});
    setAuditDiagnosticsLoadingId(null);
    setAuditDiagnosticsError("");
    try {
      const caps = (
        activeGuildIdRef.current === requestedGuildId && loadedGuildId === requestedGuildId
          ? capabilities
          : null
      ) ?? await request<Capabilities>(requestBase + "/dashboard-extensions");
      if (!isCurrentRequest()) return;
      const requests: Promise<unknown>[] = [];
      requests.push(
        caps.community ? request<CommunityData>(base + "/community") : Promise.resolve(null),
        caps.community ? request<SocialData>(requestBase + "/social") : Promise.resolve(null),
        request<ModStats>(requestBase + "/moderation/stats").catch(() => ({rows: []})),
        request<{jobs: typeof jobs}>(requestBase + "/dashboard-extensions/jobs").catch(() => ({jobs: []})),
        caps.roles ? request<RoleData>(requestBase + "/roles/lifecycle") : Promise.resolve(null),
        caps.roles ? request<RoleCatalogData>(requestBase + "/roles/catalog").catch(() => ({roles:[]})) : Promise.resolve({roles:[]}),
        caps.roles ? request<RoleChannelData>(requestBase + "/roles/channels").catch(() => ({channels:[]})) : Promise.resolve({channels:[]}),
        caps.security ? request<RecoveryData>(requestBase + "/recovery") : Promise.resolve(null),
        caps.audit_view ? request<AuditData>(requestBase + "/audit/operations") : Promise.resolve(null),
        caps.security ? request<QuarantineData>(requestBase + "/security/quarantine") : Promise.resolve(null),
        (caps.warning_policy || caps.mute_role || caps.blacklist) ? request<ModerationPolicies>(requestBase + "/moderation/policies") : Promise.resolve(null),
        caps.allowlist ? request<AllowlistData>(requestBase + "/security/allowlist") : Promise.resolve(null),
        caps.voice ? request<VoiceRuntime>(requestBase + "/voice/runtime") : Promise.resolve(null),
        (caps.channel_lock || caps.channel_unlock || caps.channel_slowmode || caps.channel_purge || caps.channel_lockdown || caps.community)
          ? request<ChannelCatalogData>(requestBase + "/channels/catalog").catch(() => ({channels:[]}))
          : Promise.resolve({channels:[]})
      );
      const [communityData, socialData, statsData, jobsData, rolesData, roleCatalogData, roleChannelData, recoveryData, auditData, quarantineData, moderationData, allowlistData, runtime, channelData] = await Promise.all(requests);
      if (!isCurrentRequest()) return;
      setCapabilities(caps);
      setLoadedGuildId(requestedGuildId);
      const rawCommunityData = communityData as CommunityData | null;
      setCommunity(rawCommunityData ? {
        ...rawCommunityData,
        ticket_panels: Array.isArray(rawCommunityData.ticket_panels) ? rawCommunityData.ticket_panels : [],
      } : null);
      const initialTicketPanels = Array.isArray(rawCommunityData?.ticket_panels) ? rawCommunityData.ticket_panels : [];
      setTicketPanelRows(initialTicketPanels);
      setTicketPanelPage(1);
      setTicketPanelStatus("all");
      setTicketPanelHasMore(false);
      setTicketPanelLoading(false);
      setTicketPanelError("");
      if (guildChanged) {
        setTicketRows([]);
        setTicketPage(1);
        setTicketStatus("all");
        setTicketMemberInput("");
        setTicketMemberFilter("");
        setTicketHasMore(false);
      }
      const socialValue = socialData as SocialData | null;
      setSocial(socialValue);
      setSocialCounterChannel(socialValue?.counters[0]?.channel_id ?? "");
      setSocialCounterMetric(socialValue?.counters[0]?.metric ?? "members");
      setSocialCounterLabel(socialValue?.counters[0]?.label_format ?? "{metric}: {value}");
      setStarboardEnabled(socialValue?.starboard?.enabled ?? false);
      setStarboardChannel(socialValue?.starboard?.channel_id ?? "");
      setStarboardThreshold(String(socialValue?.starboard?.threshold ?? 3));
      setStarboardEmoji(socialValue?.starboard?.emoji ?? "⭐");
      setStickyChannel(socialValue?.sticky[0]?.channel_id ?? "");
      setModStats(statsData as ModStats);
      setJobs((jobsData as {jobs: typeof jobs}).jobs ?? []);
      const rawRolesData = rolesData as RoleData | null;
      const normalizedRolesData: RoleData | null = rawRolesData ? {
        ...rawRolesData,
        reaction_roles: Array.isArray(rawRolesData.reaction_roles) ? rawRolesData.reaction_roles : [],
        reaction_panels: Array.isArray(rawRolesData.reaction_panels) ? rawRolesData.reaction_panels : [],
        reaction_role_conflicts: Array.isArray(rawRolesData.reaction_role_conflicts)
          ? rawRolesData.reaction_role_conflicts
          : [],
        temporary_roles: Array.isArray(rawRolesData.temporary_roles) ? rawRolesData.temporary_roles : [],
        persisted_roles: Array.isArray(rawRolesData.persisted_roles) ? rawRolesData.persisted_roles : [],
      } : null;
      setRoles(normalizedRolesData);
      setRoleCatalog((roleCatalogData as RoleCatalogData).roles ?? []);
      setRoleChannels((roleChannelData as RoleChannelData).channels ?? []);
      setAutoroleRole(normalizedRolesData?.autorole ?? "");
      setPersistentRolesEnabled((rolesData as RoleData | null)?.persistent_roles?.enabled ?? false);
      setRecovery(recoveryData as RecoveryData | null);
      const normalizedAuditData = normalizeAuditData(auditData as AuditData | null);
      setAudit(normalizedAuditData);
      const auditSettings = normalizedAuditData?.settings;
      setAuditChannel(auditSettings?.log_channel_id ?? "");
      setRetentionDays(String(auditSettings?.retention_days ?? 365));
      setReliabilityAlertsEnabled(auditSettings?.reliability_alerts_enabled ?? false);
      setReliabilityCooldownSeconds(String(auditSettings?.reliability_cooldown_seconds ?? 900));
      setQuarantine(quarantineData as QuarantineData | null);
      setModerationPolicies(moderationData as ModerationPolicies | null);
      setAllowlist(allowlistData as AllowlistData | null);
      setVoiceRuntime(runtime as VoiceRuntime | null);
      const channelRows = (channelData as ChannelCatalogData).channels ?? [];
      setManagementChannels(channelRows);
      if (!channelRows.some(channel => channel.id === channelTarget)) {
        setChannelTarget(channelRows[0]?.id ?? "");
      }
      const ticketPanelChannels = channelRows.filter(channel => channel.type === 0);
      if (!ticketPanelChannels.some(channel => channel.id === ticketPanelChannel)) {
        setTicketPanelChannel(ticketPanelChannels[0]?.id ?? "");
      }
      const textRows = channelRows.filter(channel => channel.type === 0 || channel.type === 5);
      const slowmodeRows = channelRows.filter(channel => [0, 5, 15, 16].includes(channel.type));
      if (!slowmodeRows.some(channel => channel.id === slowmodeTarget)) {
        setSlowmodeTarget(slowmodeRows[0]?.id ?? "");
      }
      if (!textRows.some(channel => channel.id === purgeTarget)) {
        setPurgeTarget(textRows[0]?.id ?? "");
      }
      setPolicyThreshold(String((moderationData as ModerationPolicies | null)?.warning_policy.threshold ?? 3));
      setPolicyWindow(String((moderationData as ModerationPolicies | null)?.warning_policy.window_days ?? 30));
      setPolicyTimeout(String((moderationData as ModerationPolicies | null)?.warning_policy.timeout_minutes ?? 60));
      setMuteRoleId((moderationData as ModerationPolicies | null)?.mute_role_id ?? "");
      setSuggestionChannel((communityData as CommunityData | null)?.settings.suggestion_channel_id ?? "");
      setReportChannel((communityData as CommunityData | null)?.settings.report_channel_id ?? "");
      setWelcomeChannel((communityData as CommunityData | null)?.settings.welcome_channel_id ?? "");
      setWelcomeMessage((communityData as CommunityData | null)?.settings.welcome_message ?? "");
      setWelcomeDmMessage((communityData as CommunityData | null)?.settings.welcome_dm_message ?? "");
      setWelcomeIncludeBots((communityData as CommunityData | null)?.settings.welcome_include_bots ?? false);
      setLeaveChannel((communityData as CommunityData | null)?.settings.leave_channel_id ?? "");
      setLeaveMessage((communityData as CommunityData | null)?.settings.leave_message ?? "");
      setBoostChannel((communityData as CommunityData | null)?.settings.boost_channel_id ?? "");
      setBoostMessage((communityData as CommunityData | null)?.settings.boost_message ?? "");
      const ticketSettings = (communityData as CommunityData | null)?.ticket_settings;
      setTicketCategory(ticketSettings?.category_id ?? "");
      setTicketStaffRole(ticketSettings?.staff_role_id ?? "");
      setTicketTranscriptChannel(ticketSettings?.transcript_channel_id ?? "");
      setLoaded(true);
      if (caps.community) {
        void loadTicketPage(
          guildChanged ? 1 : ticketPage,
          guildChanged ? "all" : ticketStatus,
          guildChanged ? "" : ticketMemberFilter,
        );
        void loadTicketPanelPage(1, "all");
      }
    } catch (reason) {
      if (isCurrentRequest()) {
        setError(reason instanceof Error ? reason.message : "Additional controls could not be loaded.");
      }
    } finally {
      if (isCurrentRequest()) setBusy(false);
    }
  }

  async function loadTicketPage(page: number, status: TicketInventoryStatus, memberId: string) {
    const requestedGuildId = guildId;
    const requestVersion = ++ticketRequestVersionRef.current;
    const normalizedMemberId = memberId.trim();
    // Clear the previous page immediately so stale or cross-filter records are
    // never presented as results for the pending query.
    setTicketRows([]);
    setTicketHasMore(false);
    if (normalizedMemberId && (
      !/^[0-9]{1,19}$/.test(normalizedMemberId)
      || BigInt(normalizedMemberId) > 9223372036854775807n
    )) {
      setTicketLoading(false);
      setTicketError("Opener ID must be a valid Discord snowflake.");
      return;
    }
    setTicketLoading(true);
    setTicketError("");
    try {
      const query = new URLSearchParams({
        limit: "25", page: String(page), status,
      });
      if (normalizedMemberId) query.set("member_id", normalizedMemberId);
      const data = await request<TicketInventoryPageData>(
        base + "/community/tickets?" + query.toString(),
      );
      if (
        activeGuildIdRef.current !== requestedGuildId
        || ticketRequestVersionRef.current !== requestVersion
      ) return;
      if (!Array.isArray(data.items) || data.items.some(item => (
        !item || !Number.isSafeInteger(item.id) || item.id <= 0
        || typeof item.channel_id !== "string" || typeof item.opener_id !== "string"
        || typeof item.status !== "string" || typeof item.has_transcript !== "boolean"
        || (item.closed_by !== null && typeof item.closed_by !== "string")
      ))) {
        setTicketRows([]);
        setTicketHasMore(false);
        setTicketError("Ticket inventory response was invalid. Refresh and try again.");
        return;
      }
      if (page > 1 && data.items.length === 0) {
        setTicketHasMore(false);
        setTicketError("No more tickets on this page.");
        return;
      }
      setTicketRows(data.items);
      setTicketPage(Number.isSafeInteger(data.page) && data.page > 0 ? data.page : page);
      setTicketStatus(status);
      setTicketMemberFilter(normalizedMemberId);
      setTicketHasMore(data.has_more === true);
    } catch (reason) {
      if (
        activeGuildIdRef.current === requestedGuildId
        && ticketRequestVersionRef.current === requestVersion
      ) {
        setTicketError(reason instanceof Error ? reason.message : "Ticket inventory could not be loaded.");
      }
    } finally {
      if (
        activeGuildIdRef.current === requestedGuildId
        && ticketRequestVersionRef.current === requestVersion
      ) setTicketLoading(false);
    }
  }

  async function loadTicketPanelPage(page: number, status: TicketPanelStatus) {
    const requestedGuildId = guildId;
    const requestVersion = ++ticketPanelRequestVersionRef.current;
    setTicketPanelLoading(true);
    setTicketPanelError("");
    try {
      const data = await request<TicketPanelPageData>(
        base + "/community/ticket-panels?limit=25&page=" + page + "&status=" + status,
      );
      if (
        activeGuildIdRef.current !== requestedGuildId
        || ticketPanelRequestVersionRef.current !== requestVersion
      ) return;
      if (!Array.isArray(data.items)) {
        setTicketPanelRows([]);
        setTicketPanelHasMore(false);
        setTicketPanelError("Ticket panel response was invalid. Refresh and try again.");
        return;
      }
      const rows = data.items;
      if (page > 1 && rows.length === 0) {
        setTicketPanelHasMore(false);
        setTicketPanelError("No more ticket panels on this page.");
        return;
      }
      setTicketPanelRows(rows);
      setTicketPanelPage(Number.isSafeInteger(data.page) && data.page > 0 ? data.page : page);
      setTicketPanelStatus(status);
      setTicketPanelHasMore(data.has_more === true);
    } catch (reason) {
      if (
        activeGuildIdRef.current === requestedGuildId
        && ticketPanelRequestVersionRef.current === requestVersion
      ) {
        setTicketPanelError(reason instanceof Error ? reason.message : "Ticket panels could not be loaded.");
      }
    } finally {
      if (
        activeGuildIdRef.current === requestedGuildId
        && ticketPanelRequestVersionRef.current === requestVersion
      ) setTicketPanelLoading(false);
    }
  }

  async function publishTicketPanel() {
    const requestedGuildId = guildId;
    if (!ticketPanelChannel) {
      setTicketPanelError("Choose a text channel before publishing a ticket panel.");
      return;
    }
    ticketPanelRequestVersionRef.current += 1;
    setBusy(true);
    setError("");
    setNotice("");
    setTicketPanelError("");
    try {
      const result = await request<{
        panel_id: number; channel_id: string; message_id: string; is_active: boolean;
      }>(base + "/community/ticket-panels", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ channel_id: ticketPanelChannel }),
      });
      if (activeGuildIdRef.current !== requestedGuildId) return;
      if (
        !result || !Number.isSafeInteger(result.panel_id) || result.panel_id <= 0
        || result.channel_id !== ticketPanelChannel || !/^[0-9]{1,20}$/.test(result.message_id)
        || result.is_active !== true
      ) {
        throw new Error("Ticket panel publication response was invalid. Check the channel before trying again.");
      }
      setNotice("Ticket panel #" + result.panel_id + " published successfully.");
      setTicketPanelPage(1);
      setLoaded(false);
      void loadTicketPanelPage(1, ticketPanelStatus);
    } catch (reason) {
      if (activeGuildIdRef.current === requestedGuildId) {
        setError(reason instanceof Error ? reason.message : "Ticket panel publication could not be confirmed. Check the channel before trying again.");
      }
    } finally {
      if (activeGuildIdRef.current === requestedGuildId) setBusy(false);
    }
  }

  async function deactivateTicketPanel(panelId: number) {
    const requestedGuildId = guildId;
    ticketPanelRequestVersionRef.current += 1;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await request<{
        panel_id: number; is_active: boolean; changed: boolean; message_updated: boolean | null;
      }>(base + "/community/ticket-panels/" + panelId, { method: "DELETE" });
      if (activeGuildIdRef.current !== requestedGuildId) return;
      if (!result || result.is_active !== false || result.panel_id !== panelId) {
        throw new Error("Ticket panel deactivation response was invalid. Refresh and try again.");
      }
      setNotice(result.message_updated === false
        ? "Ticket panel deactivated. Discord could not update the retained message; its button no longer opens tickets."
        : result.changed
          ? "Ticket panel deactivated."
          : "Ticket panel was already inactive.");
      setLoaded(false);
    } catch (reason) {
      if (activeGuildIdRef.current === requestedGuildId) {
        setError(reason instanceof Error ? reason.message : "Ticket panel could not be deactivated.");
      }
    } finally {
      if (activeGuildIdRef.current === requestedGuildId) setBusy(false);
    }
  }

  useLayoutEffect(() => {
    if (activeGuildIdRef.current === guildId) return;
    activeGuildIdRef.current = guildId;
    refreshVersionRef.current += 1;
    ticketPanelRequestVersionRef.current += 1;
    setTicketPanelRows([]);
    setTicketPanelPage(1);
    setTicketPanelStatus("all");
    setTicketPanelHasMore(false);
    setTicketPanelLoading(false);
    setTicketPanelError("");
    setCapabilities(null);
    setLoaded(false);
    setLoadedGuildId(null);
    setBusy(false);
    setError("");
    setNotice("");
    setCommunity(null);
    setSocial(null);
    setModStats(null);
    setJobs([]);
    setRoles(null);
    setRoleCatalog([]);
    setRoleChannels([]);
    setManagementChannels([]);
    setChannelTarget("");
    setSlowmodeTarget("");
    setSlowmodeSeconds("5");
    setPurgeTarget("");
    setPurgeAmount("10");
    setPurgeConfirmation("");
    setLockdownSlowSeconds("5");
    setLockdownFullConfirmation("");
    setRecovery(null);
    setAudit(null);
    setAuditDiagnosticsOpenId(null);
    setAuditDiagnosticsById({});
    setAuditDiagnosticsLoadingId(null);
    setAuditDiagnosticsError("");
    setQuarantine(null);
    setModerationPolicies(null);
    setAllowlist(null);
    setVoiceRuntime(null);
    setSuggestionChannel("");
    setReportChannel("");
    setWelcomeChannel("");
    setWelcomeMessage("");
    setWelcomeDmMessage("");
    setWelcomeIncludeBots(false);
    setLeaveChannel("");
    setLeaveMessage("");
    setBoostChannel("");
    setBoostMessage("");
    setAutoroleRole("");
    setPollChannel("");
    setPollQuestion("");
    setPollOptions("Yes|No");
    setPollDuration("3600");
    setGiveawayChannel("");
    setGiveawayPrize("");
    setGiveawayWinners("1");
    setGiveawayDuration("86400");
    setReactionPanelChannel("");
    setReactionPanelType("reaction");
    setReactionPanelMode("multi");
    setReactionPanelTitle("Choose your roles");
    setReactionPanelDescription("Pick the roles that match your interests.");
    setReactionPanelOptions([{emoji:"",label:"",role_id:""}]);
    setTempUser("");
    setTempRole("");
    setTempDuration("3600");
    setPersistUser("");
    setPersistRole("");
    setRecoveryPreview(null);
    setRecoveryToken("");
    setRecoveryReason("Dashboard structure recovery");
    setRecoveryConfirm("");
    setQuarantineRole("");
    setQuarantineAge("7");
    setVoiceChannel("");
    setPolicyThreshold("3");
    setPolicyWindow("30");
    setPolicyTimeout("60");
    setMuteRoleId("");
    setBlacklistUser("");
    setBlacklistReason("");
    setAllowlistUser("");
    setAllowlistReason("");
    setRetentionDays("365");
    setAuditChannel("");
    setReliabilityAlertsEnabled(false);
    setReliabilityCooldownSeconds("900");
    setTicketCategory("");
    setTicketStaffRole("");
    setTicketTranscriptChannel("");
    setSocialCounterChannel("");
    setSocialCounterMetric("members");
    setSocialCounterLabel("{metric}: {value}");
    setSocialCustomTrigger("");
    setSocialCustomResponse("");
    setSocialCustomCooldown("0");
    setStarboardEnabled(false);
    setStarboardChannel("");
    setStarboardThreshold("3");
    setStarboardEmoji("⭐");
    setStickyChannel("");
    setStickyContent("");
  }, [guildId]);

  useEffect(() => {
    if (open && !loaded) void refresh();
  }, [open, loaded, guildId]);

  async function mutate(fn: () => Promise<void>, success: string) {
    const requestedGuildId = guildId;
    setBusy(true); setError(""); setNotice("");
    try {
      await fn();
      if (activeGuildIdRef.current !== requestedGuildId) return;
      setNotice(success);
      setLoaded(false);
    } catch (reason) {
      if (activeGuildIdRef.current === requestedGuildId) {
        setError(reason instanceof Error ? reason.message : "Operation failed.");
      }
    } finally {
      if (activeGuildIdRef.current === requestedGuildId) setBusy(false);
    }
  }

  async function toggleAuditNotificationDiagnostics(outboxId: number) {
    const requestedGuildId = guildId;
    if (activeGuildIdRef.current !== requestedGuildId) return;
    const requestVersion = refreshVersionRef.current;
    if (auditDiagnosticsOpenId === outboxId) {
      setAuditDiagnosticsOpenId(null);
      setAuditDiagnosticsError("");
      return;
    }
    setAuditDiagnosticsOpenId(outboxId);
    setAuditDiagnosticsError("");
    if (auditDiagnosticsById[outboxId]) return;
    setAuditDiagnosticsLoadingId(outboxId);
    try {
      const details = normalizeAuditNotificationDiagnostics(await request<AuditNotificationDiagnostics>(
        base + "/audit/notifications/" + outboxId + "/diagnostics",
      ));
      if (activeGuildIdRef.current === requestedGuildId && refreshVersionRef.current === requestVersion) {
        setAuditDiagnosticsById(current => ({ ...current, [outboxId]: details }));
      }
    } catch (reason) {
      if (activeGuildIdRef.current === requestedGuildId && refreshVersionRef.current === requestVersion) {
        setAuditDiagnosticsError(reason instanceof Error ? reason.message : "Delivery diagnostics could not be loaded.");
      }
    } finally {
      if (activeGuildIdRef.current === requestedGuildId && refreshVersionRef.current === requestVersion) {
        setAuditDiagnosticsLoadingId(null);
      }
    }
  }

  if (!open && loadedGuildId === guildId && capabilities && !Object.values(capabilities).some(Boolean)) return null;
  return (
    <section className="extensions-panel" aria-label="Extended server management">
      <div className="extensions-heading">
        <div>
          <span className="panel-label">EXTENDED MANAGEMENT</span>
          <h2>More server controls</h2>
          <p className="operations-summary">Community, roles, recovery, audit delivery, quarantine and voice tooling.</p>
        </div>
        <button type="button" className="secondary-button" aria-expanded={open} onClick={() => setOpen(value => !value)}>
          {open ? "Close extended controls" : "Open extended controls"}
        </button>
      </div>

      {open && (
        <div className="operations-content">
          {!isLoadedForCurrentGuild && !busy && <button type="button" className="secondary-button" onClick={() => void refresh()}>Load extended controls</button>}
          {busy && <p role="status" className="muted">Loading server controls…</p>}

          {isLoadedForCurrentGuild
            && (capabilities?.channel_lock || capabilities?.channel_unlock || capabilities?.channel_slowmode || capabilities?.channel_purge || capabilities?.channel_lockdown) && (
            <section className="operations-subpanel" aria-label="Channel management">
              <div className="operations-subheading"><div><h3>Channel management</h3><p>Queue per-channel locks, unlocks and text-channel slowmode through Calypsa's audited bot worker.</p></div></div>
              {(capabilities.channel_lock || capabilities.channel_unlock) && <form className="operations-form" onSubmit={event => event.preventDefault()}>
                <label className="operations-wide"><span>Channel to lock or unlock</span><select value={channelTarget} onChange={event => setChannelTarget(event.target.value)} required>
                  <option value="">Choose a channel</option>
                  {managementChannels.map(channel => <option key={channel.id} value={channel.id}>
                    {channel.type === 4 ? "📁 " : channel.type === 2 || channel.type === 13 ? "🔊 " : "#"}{channel.name}
                  </option>)}
                </select></label>
                <div className="operations-wide operation-actions">
                  {capabilities.channel_lock && <button type="button" className="secondary-button" disabled={busy || !channelTarget}
                    onClick={() => void mutate(async () => {
                      await request(base + "/channels/actions", {
                        method:"POST", headers:{"Content-Type":"application/json"},
                        body:JSON.stringify({action:"lock",channel_id:channelTarget})
                      });
                    }, "Channel lock queued to Calypsa.")}>Lock channel</button>}
                  {capabilities.channel_unlock && <button type="button" className="secondary-button" disabled={busy || !channelTarget}
                    onClick={() => void mutate(async () => {
                      await request(base + "/channels/actions", {
                        method:"POST", headers:{"Content-Type":"application/json"},
                        body:JSON.stringify({action:"unlock",channel_id:channelTarget})
                      });
                    }, "Channel unlock queued to Calypsa.")}>Unlock channel</button>}
                </div>
              </form>}
              {capabilities.channel_slowmode && <form className="operations-form" onSubmit={event => {
                event.preventDefault();
                void mutate(async () => {
                  await request(base + "/channels/actions", {
                    method:"POST", headers:{"Content-Type":"application/json"},
                    body:JSON.stringify({
                      action:"slowmode",channel_id:slowmodeTarget,
                      slowmode_seconds:Number(slowmodeSeconds)
                    })
                  });
                }, "Slowmode update queued to Calypsa.");
              }}>
                <label><span>Text, announcement, forum or media channel</span><select value={slowmodeTarget} onChange={event => setSlowmodeTarget(event.target.value)} required>
                  <option value="">Choose a text channel</option>
                  {managementChannels.filter(channel => [0, 5, 15, 16].includes(channel.type)).map(channel => (
                    <option key={channel.id} value={channel.id}>#{channel.name}</option>
                  ))}
                </select></label>
                <label><span>Slowmode seconds (0 disables)</span><input type="number" min="0" max="21600" value={slowmodeSeconds}
                  onChange={event => setSlowmodeSeconds(event.target.value)} required /></label>
                <button type="submit" className="secondary-button" disabled={busy || !slowmodeTarget}>Apply slowmode</button>
              </form>}
              {capabilities.channel_purge && <form className="operations-form" aria-label="Purge messages" onSubmit={event => {
                event.preventDefault();
                const count = Number(purgeAmount);
                if (!Number.isInteger(count) || count < 1 || count > 100 || purgeConfirmation.trim() !== `PURGE ${count}`) return;
                void mutate(async () => {
                  await request(base + "/channels/actions", {
                    method:"POST", headers:{"Content-Type":"application/json"},
                    body:JSON.stringify({
                      action:"purge",channel_id:purgeTarget,amount:count,
                      confirmation:purgeConfirmation.trim()
                    })
                  });
                  setPurgeConfirmation("");
                }, `Purge of ${count} message(s) queued to Calypsa.`);
              }}>
                <label><span>Text channel to purge</span><select value={purgeTarget} onChange={event => setPurgeTarget(event.target.value)} required>
                  <option value="">Choose a text channel</option>
                  {managementChannels.filter(channel => channel.type === 0 || channel.type === 5).map(channel => (
                    <option key={channel.id} value={channel.id}>#{channel.name}</option>
                  ))}
                </select></label>
                <label><span>Maximum messages (1–100)</span><input type="number" min="1" max="100" step="1" value={purgeAmount}
                  onChange={event => { setPurgeAmount(event.target.value); setPurgeConfirmation(""); }} required /></label>
                <label className="operations-wide"><span>Type PURGE {Number(purgeAmount)} to confirm</span><input value={purgeConfirmation}
                  onChange={event => setPurgeConfirmation(event.target.value)} placeholder={`PURGE ${Number(purgeAmount)}`} autoComplete="off" required /></label>
                <button type="submit" className="danger-button"
                  disabled={busy || !purgeTarget || !Number.isInteger(Number(purgeAmount)) || Number(purgeAmount) < 1 || Number(purgeAmount) > 100 || purgeConfirmation.trim() !== `PURGE ${Number(purgeAmount)}`}>
                  Purge messages
                </button>
              </form>}
              {capabilities.channel_lockdown && <div className="operations-subpanel" aria-label="Server-wide lockdown">
                <div className="operations-subheading"><div><h4>Server-wide lockdown</h4><p>These actions affect the whole server. Disabling lockdown restores saved channel locks and each channel's pre-lockdown slowmode settings; actions require an exact confirmation phrase.</p></div></div>
                <form className="operations-form" aria-label="Full server lockdown" onSubmit={event => {
                  event.preventDefault();
                  if (lockdownFullConfirmation.trim() !== "LOCKDOWN FULL") return;
                  void mutate(async () => {
                    await request(base + "/channels/actions", {
                      method:"POST", headers:{"Content-Type":"application/json"},
                      body:JSON.stringify({action:"lockdown_full",confirmation:lockdownFullConfirmation.trim()})
                    });
                    setLockdownFullConfirmation("");
                  }, "Full server lockdown queued to Calypsa.");
                }}>
                  <label className="operations-wide"><span>Type LOCKDOWN FULL</span><input value={lockdownFullConfirmation}
                    onChange={event => setLockdownFullConfirmation(event.target.value)}
                    placeholder="LOCKDOWN FULL" autoComplete="off" required /></label>
                  <button type="submit" className="danger-button" disabled={busy || lockdownFullConfirmation.trim() !== "LOCKDOWN FULL"}>Start full lockdown</button>
                </form>
                <form className="operations-form" aria-label="Global slowmode" onSubmit={event => {
                  event.preventDefault();
                  const seconds = Number(lockdownSlowSeconds);
                  if (!Number.isInteger(seconds) || seconds < 0 || seconds > 21600) return;
                  void mutate(async () => {
                    await request(base + "/channels/actions", {
                      method:"POST", headers:{"Content-Type":"application/json"},
                      body:JSON.stringify({
                        action:"lockdown_slow",slowmode_seconds:seconds,
                      })
                    });
                  }, "Server-wide slowmode queued to Calypsa.");
                }}>
                  <label><span>Global slowmode seconds (0 restores saved settings)</span><input type="number" min="0" max="21600" value={lockdownSlowSeconds}
                    onChange={event => setLockdownSlowSeconds(event.target.value)} required /></label>
                  <button type="submit" className="danger-button"
                    disabled={busy || !Number.isInteger(Number(lockdownSlowSeconds)) || Number(lockdownSlowSeconds) < 0
                      || Number(lockdownSlowSeconds) > 21600}>
                    Apply global slowmode
                  </button>
                </form>
                <form className="operations-form" aria-label="Disable server-wide lockdown" onSubmit={event => {
                  event.preventDefault();
                  void mutate(async () => {
                    await request(base + "/channels/actions", {
                      method:"POST", headers:{"Content-Type":"application/json"},
                      body:JSON.stringify({action:"lockdown_disable"})
                    });
                  }, "Disable server-wide lockdown queued to Calypsa.");
                }}>
                  <button type="submit" className="secondary-button" disabled={busy}>
                    Disable server-wide lockdown
                  </button>
                </form>
              </div>}
              <p className="operations-wide muted">The bot rechecks Discord Manage Channels and Calypsa permissions at execution time. Mutations are queued once and never automatically replayed.</p>
            </section>
          )}

          {isLoadedForCurrentGuild && social && capabilities?.community && (
            <section className="operations-subpanel" aria-label="Community social tooling">
              <div className="operations-subheading"><div><h3>Community social tooling</h3><p>ServerStats-style counters, safe custom commands, starboard and sticky messages.</p></div></div>
              <form className="operations-form" onSubmit={event => {
                event.preventDefault();
                void mutate(async () => {
                  await request(base + "/social/counters", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({channel_id:socialCounterChannel,metric:socialCounterMetric,label_format:socialCounterLabel})});
                }, "Counter saved.");
              }}>
                <label><span>Counter channel</span><select value={socialCounterChannel} onChange={event=>setSocialCounterChannel(event.target.value)} required><option value="">Choose channel</option>{managementChannels.map(channel=><option key={channel.id} value={channel.id}>{channel.name}</option>)}</select></label>
                <label><span>Metric</span><select value={socialCounterMetric} onChange={event=>setSocialCounterMetric(event.target.value)}>{["members","humans","bots","boosts","channels","roles","online"].map(metric=><option key={metric} value={metric}>{metric}</option>)}</select></label>
                <label><span>Label format</span><input maxLength={90} value={socialCounterLabel} onChange={event=>setSocialCounterLabel(event.target.value)} placeholder="{metric}: {value}" /></label>
                <button type="submit" className="secondary-button" disabled={busy || !socialCounterChannel || !socialCounterLabel.includes("{value}")}>Save counter</button>
                <div className="operations-wide">{social.counters.length ? social.counters.map(row=><div key={row.id}>#{row.id} · {row.metric} · <code>{row.label_format}</code> <button type="button" className="danger-button" onClick={()=>void mutate(async()=>{await request(base+"/social/counters/"+row.id,{method:"DELETE"});},"Counter removed.")}>Remove</button></div>) : <span className="muted">No counters configured.</span>}</div>
              </form>
              <form className="operations-form" onSubmit={event => {
                event.preventDefault();
                void mutate(async () => {
                  await request(base + "/social/custom-commands", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({trigger:socialCustomTrigger,response:socialCustomResponse,cooldown_seconds:Number(socialCustomCooldown)})});
                  setSocialCustomTrigger(""); setSocialCustomResponse("");
                }, "Custom command saved.");
              }}>
                <label><span>Trigger</span><input maxLength={64} value={socialCustomTrigger} onChange={event=>setSocialCustomTrigger(event.target.value)} placeholder="rules" required /></label>
                <label><span>Cooldown (seconds)</span><input type="number" min="0" max="3600" value={socialCustomCooldown} onChange={event=>setSocialCustomCooldown(event.target.value)} /></label>
                <label className="operations-wide"><span>Response</span><textarea maxLength={2000} value={socialCustomResponse} onChange={event=>setSocialCustomResponse(event.target.value)} required /></label>
                <p className="muted operations-wide">Placeholders: {`{user}`}, {`{mention}`}, {`{username}`}, {`{display_name}`}, {`{server}`}, {`{server_id}`}, {`{member_count}`}, {`{user_id}`}, {`{channel}`}.</p>
                <button type="submit" className="secondary-button" disabled={busy || !socialCustomTrigger.trim() || !socialCustomResponse.trim()}>Save custom command</button>
                <div className="operations-wide">{social.custom_commands.length ? social.custom_commands.map(row=><div key={row.id}><strong>{row.trigger}</strong> · {row.cooldown_seconds}s · {row.response.slice(0,120)} <button type="button" className="danger-button" onClick={()=>void mutate(async()=>{await request(base+"/social/custom-commands/"+encodeURIComponent(row.trigger),{method:"DELETE"});},"Custom command removed.")}>Remove</button></div>) : <span className="muted">No custom commands configured.</span>}</div>
              </form>
              <form className="operations-form" onSubmit={event => {
                event.preventDefault();
                void mutate(async () => {
                  await request(base + "/social/starboard", {method:"PUT", headers:{"Content-Type":"application/json"}, body:JSON.stringify({enabled:starboardEnabled,channel_id:starboardChannel||null,emoji:starboardEmoji,threshold:Number(starboardThreshold)})});
                }, "Starboard settings saved.");
              }}>
                <label><span>Starboard enabled</span><input type="checkbox" checked={starboardEnabled} onChange={event=>setStarboardEnabled(event.target.checked)} /></label>
                <label><span>Starboard channel</span><select value={starboardChannel} onChange={event=>setStarboardChannel(event.target.value)}><option value="">Choose channel</option>{managementChannels.filter(channel=>channel.type===0 || channel.type===5).map(channel=><option key={channel.id} value={channel.id}>#{channel.name}</option>)}</select></label>
                <label><span>Threshold</span><input type="number" min="1" max="100" value={starboardThreshold} onChange={event=>setStarboardThreshold(event.target.value)} /></label>
                <label><span>Emoji</span><input maxLength={16} value={starboardEmoji} onChange={event=>setStarboardEmoji(event.target.value)} /></label>
                <button type="submit" className="secondary-button" disabled={busy || (starboardEnabled && !starboardChannel)}>Save starboard</button>
              </form>
              <form className="operations-form" onSubmit={event => {
                event.preventDefault();
                void mutate(async () => {
                  await request(base + "/social/sticky", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({channel_id:stickyChannel,content:stickyContent})});
                  setStickyContent("");
                }, "Sticky message configured.");
              }}>
                <label><span>Sticky channel</span><select value={stickyChannel} onChange={event=>setStickyChannel(event.target.value)} required><option value="">Choose channel</option>{managementChannels.filter(channel=>channel.type===0 || channel.type===5).map(channel=><option key={channel.id} value={channel.id}>#{channel.name}</option>)}</select></label>
                <label className="operations-wide"><span>Sticky content</span><textarea maxLength={2000} value={stickyContent} onChange={event=>setStickyContent(event.target.value)} required /></label>
                <button type="submit" className="secondary-button" disabled={busy || !stickyChannel || !stickyContent.trim()}>Set sticky message</button>
                <div className="operations-wide">{social.sticky.length ? social.sticky.map(row=><div key={row.id}><span>#{row.channel_id} · {row.content.slice(0,120)}</span> <button type="button" className="danger-button" onClick={()=>void mutate(async()=>{await request(base+"/social/sticky/"+row.channel_id,{method:"DELETE"});},"Sticky message removed.")}>Remove</button></div>) : <span className="muted">No sticky messages configured.</span>}</div>
              </form>
            </section>
          )}
          {isLoadedForCurrentGuild && community && capabilities?.community && (
            <section className="operations-subpanel" aria-label="Community management">
              <div className="operations-subheading"><div><h3>Community management</h3><p>Review suggestions and reports, inspect giveaways/tickets, and configure destinations.</p></div></div>
              <form className="operations-form" onSubmit={event => {
                event.preventDefault();
                void mutate(async () => {
                  const options = pollOptions.split("|").map(value => value.trim()).filter(Boolean);
                  await request(base + "/community/polls", {
                    method:"POST",headers:{"Content-Type":"application/json"},
                    body:JSON.stringify({channel_id:pollChannel,question:pollQuestion,options,duration_seconds:Number(pollDuration)})
                  });
                }, "Poll queued to the bot.");
              }}>
                <label><span>Poll channel ID</span><input value={pollChannel} onChange={event=>setPollChannel(event.target.value)} required /></label>
                <label><span>Poll duration (seconds)</span><input type="number" min="60" max="604800" value={pollDuration} onChange={event=>setPollDuration(event.target.value)} required /></label>
                <label className="operations-wide"><span>Question</span><input value={pollQuestion} onChange={event=>setPollQuestion(event.target.value)} required /></label>
                <label className="operations-wide"><span>Options separated by |</span><input value={pollOptions} onChange={event=>setPollOptions(event.target.value)} required /></label>
                {capabilities.community_poll && <button type="submit" className="secondary-button" disabled={busy}>Queue poll</button>}
              </form>
              <form className="operations-form" onSubmit={event => {
                event.preventDefault();
                void mutate(async () => {
                  await request(base + "/community/giveaways", {
                    method:"POST",headers:{"Content-Type":"application/json"},
                    body:JSON.stringify({channel_id:giveawayChannel,prize:giveawayPrize,winner_count:Number(giveawayWinners),duration_seconds:Number(giveawayDuration)})
                  });
                }, "Giveaway queued to the bot.");
              }}>
                <label><span>Giveaway channel ID</span><input value={giveawayChannel} onChange={event=>setGiveawayChannel(event.target.value)} required /></label>
                <label><span>Duration (seconds)</span><input type="number" min="60" max="2592000" value={giveawayDuration} onChange={event=>setGiveawayDuration(event.target.value)} required /></label>
                <label><span>Winner count</span><input type="number" min="1" max="10" value={giveawayWinners} onChange={event=>setGiveawayWinners(event.target.value)} required /></label>
                <label className="operations-wide"><span>Prize</span><input value={giveawayPrize} onChange={event=>setGiveawayPrize(event.target.value)} required /></label>
                <button type="submit" className="secondary-button" disabled={busy}>Queue giveaway</button>
              </form>
              <form className="operations-form" onSubmit={event => {
                event.preventDefault();
                void mutate(async () => {
                  await request(base + "/community/settings", {
                    method:"PUT", headers:{"Content-Type":"application/json"},
                    body:JSON.stringify({
                      suggestion_channel_id: suggestionChannel.trim() || null,
                      report_channel_id: reportChannel.trim() || null,
                      welcome_channel_id: welcomeChannel.trim() || null,
                      welcome_message: welcomeMessage.trim() || null,
                      welcome_dm_message: welcomeDmMessage.trim() || null,
                      welcome_include_bots: welcomeIncludeBots,
                      leave_channel_id: leaveChannel.trim() || null,
                      leave_message: leaveMessage.trim() || null,
                      boost_channel_id: boostChannel.trim() || null,
                      boost_message: boostMessage.trim() || null
                    })
                  });
                }, "Community destinations updated.");
              }}>
                <label><span>Suggestion channel ID</span><input inputMode="numeric" value={suggestionChannel} onChange={event => setSuggestionChannel(event.target.value)} /></label>
                <label><span>Report channel ID</span><input inputMode="numeric" value={reportChannel} onChange={event => setReportChannel(event.target.value)} /></label>
                <div className="operations-wide"><h4>Welcome messages</h4><p>Send a public greeting and an optional private DM when a member joins. Bot accounts are excluded by default.</p></div>
                <label><span>Welcome channel ID</span><input inputMode="numeric" value={welcomeChannel} onChange={event => setWelcomeChannel(event.target.value)} /></label>
                <label className="operations-wide"><span>Welcome message</span><textarea maxLength={1500} value={welcomeMessage} onChange={event => setWelcomeMessage(event.target.value)} placeholder="Welcome {mention} to {server}! You are member #{member_count}." /></label>
                <label className="operations-wide"><span>Optional welcome DM</span><textarea maxLength={1500} value={welcomeDmMessage} onChange={event => setWelcomeDmMessage(event.target.value)} placeholder="Hi {user}, welcome to {server}." /></label>
                <label className="operations-wide"><input type="checkbox" checked={welcomeIncludeBots} onChange={event => setWelcomeIncludeBots(event.target.checked)} /> Include bot accounts in public welcome messages</label>
                <div className="operations-wide"><h4>Leave messages</h4><p>Announce when a member leaves. The member is not pinged.</p></div>
                <label><span>Leave channel ID</span><input inputMode="numeric" value={leaveChannel} onChange={event => setLeaveChannel(event.target.value)} /></label>
                <label className="operations-wide"><span>Leave message</span><textarea maxLength={1500} value={leaveMessage} onChange={event => setLeaveMessage(event.target.value)} placeholder="{user} has left {server}. We now have {member_count} members." /></label>
                <div className="operations-wide"><h4>Server boost messages</h4><p>Celebrate when a member starts boosting the server.</p></div>
                <label><span>Boost channel ID</span><input inputMode="numeric" value={boostChannel} onChange={event => setBoostChannel(event.target.value)} /></label>
                <label className="operations-wide"><span>Boost message</span><textarea maxLength={1500} value={boostMessage} onChange={event => setBoostMessage(event.target.value)} placeholder="Thank you {mention} for boosting {server}!" /></label>
                <p className="operations-wide muted">Placeholders: {"{user}"}, {"{mention}"}, {"{username}"}, {"{display_name}"}, {"{server}"}, {"{member_count}"}, {"{user_id}"}, {"{server_id}"}, {"{account_created}"}.</p>
                <button className="secondary-button" type="submit" disabled={busy}>Save community and greeting settings</button>
              </form>
              <form className="operations-form" onSubmit={event=>{event.preventDefault();void mutate(async()=>{
                await request(base+"/community/tickets/settings",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({
                  category_id:ticketCategory||null, staff_role_id:ticketStaffRole||null, transcript_channel_id:ticketTranscriptChannel||null
                })});
              },"Ticket settings saved.");}}>
                <label><span>Ticket category ID</span><input value={ticketCategory} onChange={event=>setTicketCategory(event.target.value)} /></label>
                <label><span>Ticket staff role ID</span><input value={ticketStaffRole} onChange={event=>setTicketStaffRole(event.target.value)} /></label>
                <label><span>Transcript channel ID</span><input value={ticketTranscriptChannel} onChange={event=>setTicketTranscriptChannel(event.target.value)} /></label>
                <button type="submit" className="secondary-button" disabled={busy}>Save ticket settings</button>
              </form>
              <div className="operations-health">
                <span>{community.suggestions.length} suggestions</span><span>{community.reports.length} reports</span>
                <span>{community.polls.length} polls</span><span>{community.giveaways.length} giveaways</span>
                <span>{community.tickets.length} tickets</span><span>{community.afk.length} AFK records</span>
                <span>{(community.invites ?? []).length} tracked joins</span>
              </div>
              <ul className="operations-list">
                {community.suggestions.slice(0, 8).map(item => (
                  <li key={"s"+item.id}><div><strong>Suggestion #{item.id} · {item.status}</strong><span>Author {item.author_id} · {date(item.created_at)}</span><p>{item.content}</p></div>
                    <div className="operation-actions">
                      {["considering","approved","rejected"].map(status => <button key={status} type="button" className="secondary-button" disabled={busy || item.status === status}
                        onClick={() => void mutate(async () => {
                          await request(base + "/community/suggestions/" + item.id + "/review", {
                            method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({status})
                          });
                        }, "Suggestion review saved.")}>{status}</button>)}
                    </div>
                  </li>
                ))}
                <li key="ticket-inventory-heading">
                  <div>
                    <strong>Ticket inventory and history</strong>
                    <span>Guild-scoped metadata only · Transcript contents are never returned to the Dashboard.</span>
                  </div>
                  {community.ticket_summary ? (
                    <div className="operations-health" role="group" aria-label="Ticket operations summary">
                      <span>{community.ticket_summary.open_tickets} open {community.ticket_summary.open_tickets === 1 ? "ticket" : "tickets"}</span>
                      <span>{community.ticket_summary.closed_tickets} closed {community.ticket_summary.closed_tickets === 1 ? "ticket" : "tickets"}</span>
                      <span>{community.ticket_summary.other_tickets} other {community.ticket_summary.other_tickets === 1 ? "ticket" : "tickets"}</span>
                      <span>{community.ticket_summary.active_panels} active {community.ticket_summary.active_panels === 1 ? "panel" : "panels"}</span>
                      <span>{community.ticket_summary.inactive_panels} inactive {community.ticket_summary.inactive_panels === 1 ? "panel" : "panels"}</span>
                    </div>
                  ) : null}
                  <div className="operation-actions" role="group" aria-label="Ticket inventory pagination">
                    <label>
                      Ticket status
                      <select aria-label="Ticket status filter" className="secondary-button"
                        value={ticketStatus} disabled={ticketLoading}
                        onChange={event => void loadTicketPage(1, event.target.value as TicketInventoryStatus, ticketMemberFilter)}>
                        <option value="all">All</option>
                        <option value="open">Open</option>
                        <option value="closed">Closed</option>
                        <option value="other">Other</option>
                      </select>
                    </label>
                    <form className="operations-form" aria-label="Ticket opener filter" onSubmit={event => {
                      event.preventDefault();
                      void loadTicketPage(1, ticketStatus, ticketMemberInput);
                    }}>
                      <label>
                        <span>Opener Discord ID</span>
                        <input aria-label="Ticket opener Discord ID" inputMode="numeric" maxLength={19}
                          value={ticketMemberInput} disabled={ticketLoading}
                          onChange={event => setTicketMemberInput(event.target.value)} placeholder="Optional member ID" />
                      </label>
                      <button type="submit" className="secondary-button" disabled={ticketLoading}>Apply</button>
                      <button type="button" className="secondary-button" disabled={ticketLoading || !ticketMemberFilter}
                        onClick={() => { setTicketMemberInput(""); void loadTicketPage(1, ticketStatus, ""); }}>Clear</button>
                    </form>
                    <span>Page {ticketPage}</span>
                    <button type="button" className="secondary-button" aria-label="Previous ticket page"
                      disabled={ticketLoading || ticketPage <= 1}
                      onClick={() => void loadTicketPage(ticketPage - 1, ticketStatus, ticketMemberFilter)}>Previous</button>
                    <button type="button" className="secondary-button" aria-label="Next ticket page"
                      disabled={ticketLoading || !ticketHasMore}
                      onClick={() => void loadTicketPage(ticketPage + 1, ticketStatus, ticketMemberFilter)}>Next</button>
                  </div>
                  {ticketLoading && <small>Loading tickets…</small>}
                  {ticketError && <p role="alert">{ticketError}</p>}
                </li>
                {ticketRows.map(item => (
                  <li key={"t"+item.id}>
                    <div>
                      <strong>Ticket #{item.id} · {item.status}</strong>
                      <span>Channel {item.channel_id} · Opener {item.opener_id} · Created {date(item.created_at)}</span>
                      <span>Closed by {item.closed_by ?? "—"} · Closed {date(item.closed_at)}</span>
                      <span>{item.has_transcript ? "Transcript retained" : "No transcript stored"}</span>
                    </div>
                    {item.status === "open" && <button type="button" className="danger-button" disabled={busy || ticketLoading} onClick={()=>void mutate(async()=>{
                      await request(base+"/community/tickets/close",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({channel_id:item.channel_id})});
                    },"Ticket close queued to the bot.")}>Close ticket</button>}
                  </li>
                ))}
                {ticketRows.length === 0 && !ticketLoading && !ticketError && (
                  <li key="ticket-inventory-empty"><span>No tickets match this filter.</span></li>
                )}
                <li key="ticket-panels-heading">
                  <div>
                    <strong>Persistent ticket panels</strong>
                    <span>Publish, inspect and deactivate persistent ticket panels from the Dashboard.</span>
                  </div>
                  <div className="operation-actions" role="group" aria-label="Ticket panel pagination">
                    <label>
                      Panel status
                      <select aria-label="Ticket panel status filter" className="secondary-button"
                        value={ticketPanelStatus} disabled={ticketPanelLoading}
                        onChange={event => void loadTicketPanelPage(1, event.target.value as TicketPanelStatus)}>
                        <option value="all">All</option>
                        <option value="active">Active</option>
                        <option value="inactive">Inactive</option>
                      </select>
                    </label>
                    <span>Page {ticketPanelPage}</span>
                    <button type="button" className="secondary-button" aria-label="Previous ticket panel page" disabled={ticketPanelLoading || ticketPanelPage <= 1}
                      onClick={() => void loadTicketPanelPage(ticketPanelPage - 1, ticketPanelStatus)}>Previous</button>
                    <button type="button" className="secondary-button" aria-label="Next ticket panel page" disabled={ticketPanelLoading || !ticketPanelHasMore}
                      onClick={() => void loadTicketPanelPage(ticketPanelPage + 1, ticketPanelStatus)}>Next</button>
                  </div>
                  {ticketPanelLoading && <small>Loading ticket panels…</small>}
                  {ticketPanelError && <p role="alert">{ticketPanelError}</p>}
                </li>
                <li key="ticket-panel-publish">
                  <form className="operations-form" aria-label="Publish ticket panel" onSubmit={event => {
                    event.preventDefault();
                    void publishTicketPanel();
                  }}>
                    <label>
                      <span>Panel channel</span>
                      <select aria-label="Ticket panel channel" value={ticketPanelChannel}
                        onChange={event => setTicketPanelChannel(event.target.value)} required>
                        <option value="">Choose a text channel</option>
                        {managementChannels.filter(channel => channel.type === 0).map(channel => (
                          <option key={channel.id} value={channel.id}>#{channel.name}</option>
                        ))}
                      </select>
                    </label>
                    <button type="submit" className="secondary-button"
                      disabled={busy || ticketPanelLoading || !ticketPanelChannel}>
                      Publish ticket panel
                    </button>
                    <p className="muted operations-wide">Calypsa posts an inert placeholder first, then activates its persistent ticket button only after the panel is safely registered. Discord publish requests are never automatically retried.</p>
                  </form>
                </li>
                {ticketPanelRows.map(item => (
                  <li key={"tp"+item.id}>
                    <div>
                      <strong>Ticket panel #{item.id} · {item.is_active ? "Active" : "Inactive"}</strong>
                      <span>Channel {item.channel_id} · Published by {item.created_by} · {date(item.created_at)}</span>
                    </div>
                    <div className="operation-actions">
                      {discordMessageUrl(guildId, item.channel_id, item.message_id) && (
                        <a className="secondary-button" href={discordMessageUrl(guildId, item.channel_id, item.message_id)!}
                          target="_blank" rel="noopener noreferrer">Open panel message</a>
                      )}
                      {item.is_active && (
                        <button type="button" className="secondary-button" disabled={busy || ticketPanelLoading}
                          onClick={() => void deactivateTicketPanel(item.id)}>Deactivate panel</button>
                      )}
                    </div>
                  </li>
                ))}
                {ticketPanelRows.length === 0 && !ticketPanelLoading && !ticketPanelError && (
                  <li key="ticket-panels-empty"><span>No persistent ticket panels match this filter.</span></li>
                )}
                {community.reports.slice(0, 8).map(item => (
                  <li key={"r"+item.id}><div><strong>Report #{item.id} · {item.status}</strong><span>Reporter {item.reporter_id} · Target {item.target_id} · {date(item.created_at)}</span><p>{item.reason}</p></div>
                    <div className="operation-actions">{["reviewing","resolved","dismissed"].map(status =>
                      <button key={status} type="button" className="secondary-button" disabled={busy || item.status === status}
                        onClick={() => void mutate(async () => {
                          await request(base + "/community/reports/" + item.id + "/status", {
                            method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({status})
                          });
                        }, "Report status updated.")}>{status}</button>)}</div>
                  </li>
                ))}
              </ul>
              <section className="operations-subpanel" aria-label="Invite tracking">
                <div className="operations-subheading"><div><h4>Invite activity</h4><p>Recent join attribution. Ambiguous or unavailable invite usage is shown without guessing an inviter.</p></div></div>
                {(community.invites ?? []).length === 0 ? (
                  <p className="muted">No tracked joins yet. Invite attribution requires the bot's Manage Server permission to read invite usage.</p>
                ) : (
                  <ul className="operations-list">
                    {(community.invites ?? []).slice(0, 50).map(item => (
                      <li key={item.member_id}>
                        <div>
                          <strong>Member {item.member_id}</strong>
                          <span>Inviter {item.inviter_id ?? "Unknown"} · Code {item.invite_code ?? "Unavailable"} · {item.source}</span>
                          <small>
                            {date(item.joined_at)} · Account created {date(item.account_created_at)}
                            {item.new_account_at_join && item.account_age_days_at_join !== null
                              ? ` · New account (${item.account_age_days_at_join} ${item.account_age_days_at_join === 1 ? "day" : "days"} old at join)`
                              : item.account_age_days_at_join === null
                                ? " · Account age unavailable"
                                : ` · Account age ${item.account_age_days_at_join} day(s) at join`}
                          </small>
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
              <section className="operations-subpanel" aria-label="Invite leaderboard">
                <div className="operations-subheading"><div><h4>Top inviters</h4><p>Counts include confirmed single-use invite attributions only.</p></div></div>
                {(community.invite_leaderboard ?? []).length === 0 ? (
                  <p className="muted">No confirmed inviter counts yet.</p>
                ) : (
                  <ol className="operations-list">
                    {(community.invite_leaderboard ?? []).slice(0, 10).map((item, index) => (
                      <li key={item.inviter_id}>
                        <div><strong>#{index + 1} · Member {item.inviter_id}</strong><span>{item.invite_count} confirmed invite{item.invite_count === 1 ? "" : "s"}</span></div>
                      </li>
                    ))}
                  </ol>
                )}
              </section>
            </section>
          )}

          {isLoadedForCurrentGuild && roles && capabilities?.roles && (
            <section className="operations-subpanel" aria-label="Role lifecycle">
              <div className="operations-subheading"><div><h3>Role management</h3><p>Configure autoroles and temporary roles, or publish self-service role panels with reactions, buttons and dropdowns.</p></div></div>
              <form className="operations-form" onSubmit={event => {
                event.preventDefault();
                void mutate(async () => {
                  await request(base + "/roles/autorole", {
                    method:"PUT", headers:{"Content-Type":"application/json"}, body:JSON.stringify({role_id: autoroleRole.trim()})
                  });
                }, "Autorole updated.");
              }}>
                <label className="operations-wide"><span>Autorole role ID</span><input inputMode="numeric" value={autoroleRole} onChange={event => setAutoroleRole(event.target.value)} placeholder="Role ID" required /></label>
                <button type="submit" className="secondary-button" disabled={busy}>Set autorole</button>
                <button type="button" className="danger-button" disabled={busy} onClick={() => void mutate(async () => { await request(base + "/roles/autorole",{method:"DELETE"}); }, "Autorole cleared.")}>Clear autorole</button>
              </form>
              <form className="operations-form" aria-label="Persistent member roles" onSubmit={event => {
                event.preventDefault();
                void mutate(async () => {
                  await request(base + "/roles/persistent", {
                    method:"PUT", headers:{"Content-Type":"application/json"},
                    body:JSON.stringify({enabled:persistentRolesEnabled})
                  });
                }, persistentRolesEnabled ? "Persistent roles enabled." : "Persistent roles disabled.");
              }}>
                <label className="operations-wide">
                  <input type="checkbox" checked={persistentRolesEnabled} onChange={event=>setPersistentRolesEnabled(event.target.checked)} />
                  <span>Remember safe member roles when they leave and restore them if they rejoin.</span>
                </label>
                <p className="muted operations-wide">Stored snapshots: {roles.persistent_roles?.snapshot_count ?? 0}. Temporary roles, managed roles and roles with administrative or moderation permissions are excluded. Existing snapshots remain stored when this setting is disabled.</p>
                <button type="submit" className="secondary-button" disabled={busy}>Save persistent-role setting</button>
              </form>
              <form className="operations-form" aria-label="Create reaction role panel" onChange={() => setRolePanelValidationError("")} onSubmit={event => {
                event.preventDefault();
                if (!reactionPanelTitle.trim() || reactionPanelTitle.trim().length > 256) {
                  setRolePanelValidationError("Panel title must contain 1–256 characters.");
                  return;
                }
                if (reactionPanelDescription.trim().length > 4000) {
                  setRolePanelValidationError("Panel description cannot exceed 4,000 characters.");
                  return;
                }
                const validation = validateRolePanelOptions(reactionPanelType, reactionPanelOptions);
                if (!validation.valid) {
                  setRolePanelValidationError(validation.error);
                  return;
                }
                setRolePanelValidationError("");
                void mutate(async () => {
                  await request(base + "/roles/reaction-panels", {
                    method:"POST", headers:{"Content-Type":"application/json"},
                    body:JSON.stringify({
                      channel_id:reactionPanelChannel.trim(), title:reactionPanelTitle.trim(),
                      description:reactionPanelDescription.trim(), panel_type:reactionPanelType,
                      selection_mode:reactionPanelMode, options:validation.options
                    })
                  });
                }, "Role panel published to Discord.");
              }}>
                <label><span>Post panel in</span><select value={reactionPanelChannel} onChange={event => setReactionPanelChannel(event.target.value)} required>
                  <option value="">Choose a text channel</option>
                  {roleChannels.map(channel => <option key={channel.id} value={channel.id}>#{channel.name}</option>)}
                </select></label>
                <label><span>Interaction type</span><select value={reactionPanelType} onChange={event => setReactionPanelType(event.target.value as "reaction"|"buttons"|"select")}>
                  <option value="reaction">Emoji reactions</option><option value="buttons">Buttons</option><option value="select">Dropdown menu</option>
                </select></label>
                <label><span>Role selection</span><select value={reactionPanelMode} onChange={event => setReactionPanelMode(event.target.value as "multi"|"unique")}>
                  <option value="multi">Multiple roles allowed</option><option value="unique">One role at a time</option>
                </select></label>
                <label><span>Panel title</span><input value={reactionPanelTitle} maxLength={256} onChange={event => setReactionPanelTitle(event.target.value)} required /></label>
                <label className="operations-wide"><span>Description</span><input value={reactionPanelDescription} maxLength={4000} onChange={event => setReactionPanelDescription(event.target.value)} /></label>
                {reactionPanelOptions.map((option,index) => <div className="operations-wide reaction-role-option" key={index}>
                  <label><span>Emoji {index + 1}</span><input value={option.emoji} onChange={event => setReactionPanelOptions(current => current.map((item,itemIndex) => itemIndex === index ? {...item,emoji:event.target.value} : item))}
                    placeholder={reactionPanelType === "reaction" ? "🎮 or <:name:id>" : "Optional"} required={reactionPanelType === "reaction"} /></label>
                  <label><span>Option label</span><input value={option.label} maxLength={80} onChange={event => setReactionPanelOptions(current => current.map((item,itemIndex) => itemIndex === index ? {...item,label:event.target.value} : item))}
                    placeholder="Genshin Impact" required /></label>
                  <label><span>Discord role</span><select value={option.role_id} onChange={event => setReactionPanelOptions(current => current.map((item,itemIndex) => itemIndex === index ? {...item,role_id:event.target.value} : item))} required>
                    <option value="">Choose a role</option>
                    {roleCatalog.map(role => <option key={role.id} value={role.id}>{role.name} · {role.id}</option>)}
                  </select></label>
                  <button type="button" className="danger-button" disabled={busy || reactionPanelOptions.length <= 1} onClick={() => { setRolePanelValidationError(""); setReactionPanelOptions(current => current.filter((_item,itemIndex) => itemIndex !== index)); }}>Remove</button>
                </div>)}
                <div className="operations-wide operation-actions">
                  <span className="muted">{roleChannels.length} text channels · {roleCatalog.length} assignable roles.</span>
                  <button type="button" className="secondary-button" disabled={busy || reactionPanelOptions.length >= 25} onClick={() => { setRolePanelValidationError(""); setReactionPanelOptions(current => [...current,{emoji:"",label:"",role_id:""}]); }}>Add option</button>
                </div>
                <p className="operations-wide muted">
                  Emoji reactions need a unique emoji per option. Buttons and dropdowns can use an optional emoji.
                  Calypsa only offers roles below its highest role and excludes admin/moderation permissions from self-assignment.
                </p>
                {rolePanelValidationError && <p className="operations-wide operation-bad" role="alert">{rolePanelValidationError}</p>}
                <button type="submit" className="secondary-button" disabled={busy || !reactionPanelOptions.some(option => option.label.trim() && option.role_id)}>Publish role panel</button>
              </form>
              {roles.reaction_role_conflicts?.length ? <div className="operations-wide operation-preview" role="alert">
                <strong>Conflicting reaction-role mappings need attention</strong>
                <p className="operation-bad">
                  These reactions match both a legacy mapping and a published reaction panel. Calypsa now refuses the ambiguous reaction so it cannot grant an arbitrary role. Remove the matching legacy mapping below to restore the panel.
                </p>
                <ul className="operations-list" aria-label="Conflicting reaction-role mappings">
                  {roles.reaction_role_conflicts.map(conflict => <li key={conflict.legacy_mapping_id}>
                    <div>
                      <strong>{conflict.emoji} · conflicting role mappings</strong>
                      <span>Message {conflict.message_id} · legacy role {conflict.legacy_role_id} · panel role {conflict.panel_role_id}</span>
                    </div>
                  </li>)}
                </ul>
              </div> : null}
              {roles.reaction_panels?.length ? <ul className="operations-list" aria-label="Published role panels">
                {roles.reaction_panels.map(panel => {
                  const messageUrl = discordMessageUrl(guildId, panel.channel_id, panel.message_id);
                  return <li key={panel.message_id}><div>
                    <strong>{panel.panel_type.toUpperCase()} · {panel.selection_mode === "unique" ? "ONE ROLE" : "MULTI ROLE"}</strong>
                    <span>Channel {panel.channel_id} · Message {panel.message_id} · {panel.options.length} options</span>
                    {messageUrl && <a className="operation-discord-link" href={messageUrl} target="_blank" rel="noopener noreferrer">Open in Discord ↗</a>}
                    <small>{panel.options.map(option => (option.emoji ? option.emoji + " → " : "") + (roleCatalog.find(role => role.id === option.role_id)?.name ?? option.role_id)).join(" · ")}</small>
                  </div>
                  <button type="button" className="danger-button" disabled={busy} onClick={() => void mutate(async () => {
                    await request(base + "/roles/reaction-panels/" + encodeURIComponent(panel.message_id), {method:"DELETE"});
                  }, "Role panel deleted from Discord.")}>Delete panel</button></li>;
                })}
              </ul> : <p className="empty-state">No published role panels yet.</p>}
              {roles.reaction_roles.length > 0 && <ul className="operations-list" aria-label="Legacy reaction mappings">
                <li><div><strong>Legacy reaction mappings</strong><span>Older manually-configured mappings remain available below.</span></div></li>
                {roles.reaction_roles.filter((item, index) =>
                  index < 12 || roles.reaction_role_conflicts?.some(
                    conflict => conflict.legacy_mapping_id === item.id,
                  )
                ).map(item => <li key={item.id}>
                  <div><strong>{item.emoji} → {item.role_id}</strong><span>Message {item.message_id} · Channel {item.channel_id}</span></div>
                  <button type="button" className="danger-button" disabled={busy} onClick={() => void mutate(async () => {
                    await request(base + "/roles/reaction?message_id=" + encodeURIComponent(item.message_id) + "&emoji=" + encodeURIComponent(item.emoji), {method:"DELETE"});
                  }, "Reaction mapping removed.")}>Remove mapping</button>
                </li>)}
              </ul>}
              <form className="operations-form" aria-label="Persist a member role" onSubmit={event => {
                event.preventDefault();
                void mutate(async () => {
                  await request(base + "/roles/persisted", {
                    method:"POST", headers:{"Content-Type":"application/json"},
                    body:JSON.stringify({user_id:persistUser.trim(),role_id:persistRole.trim()})
                  });
                }, "Persistent role saved.");
              }}>
                <label><span>Member ID</span><input inputMode="numeric" value={persistUser} onChange={event => setPersistUser(event.target.value)} placeholder="Member ID" required /></label>
                <label><span>Role ID</span><input inputMode="numeric" value={persistRole} onChange={event => setPersistRole(event.target.value)} placeholder="Role ID" required /></label>
                <button type="submit" className="secondary-button" disabled={busy || !persistUser.trim() || !persistRole.trim()}>Persist role</button>
              </form>
              {roles.persisted_roles.length > 0 ? <ul className="operations-list" aria-label="Persisted role mappings">
                {roles.persisted_roles.map(item => <li key={item.id}><div>
                  <strong>Member {item.user_id} → {roleCatalog.find(role => role.id === item.role_id)?.name ?? item.role_id}</strong>
                  <span>Role {item.role_id}{item.created_at ? " · " + date(item.created_at) : ""}</span>
                </div>
                <button type="button" className="danger-button" disabled={busy} onClick={() => void mutate(async () => {
                  await request(base + "/roles/persisted?user_id=" + encodeURIComponent(item.user_id) + "&role_id=" + encodeURIComponent(item.role_id), {method:"DELETE"});
                }, "Persistent role removed.")}>Remove</button></li>)}
              </ul> : <p className="empty-state">No persisted role mappings yet.</p>}
              <form className="operations-form" onSubmit={event => {
                event.preventDefault();
                void mutate(async () => {
                  await request(base + "/roles/temporary", {
                    method:"POST", headers:{"Content-Type":"application/json"},
                    body:JSON.stringify({user_id:tempUser,role_id:tempRole,duration_seconds:Number(tempDuration)})
                  });
                }, "Temporary role queued to the bot.");
              }}>
                <label><span>Member ID</span><input value={tempUser} onChange={event => setTempUser(event.target.value)} required /></label>
                <label><span>Role ID</span><input value={tempRole} onChange={event => setTempRole(event.target.value)} required /></label>
                <label><span>Duration seconds</span><input type="number" min="60" max="2592000" value={tempDuration} onChange={event => setTempDuration(event.target.value)} required /></label>
                <button type="submit" className="secondary-button" disabled={busy}>Grant temporary role</button>
              </form>
              <div className="operations-health"><span>{roles.temporary_roles.length} active temporary roles</span><span>{roles.persisted_roles.length} persisted role mappings</span><span>Autorole: {roles.autorole ?? "not configured"}</span></div>
            </section>
          )}

          {isLoadedForCurrentGuild && recovery && capabilities?.security && (
            <section className="operations-subpanel" aria-label="Structure recovery">
              <div className="operations-subheading"><div><h3>Structure recovery</h3><p>Preview and restore deleted channels or roles using actor-bound, expiring authorization.</p></div></div>
              <ul className="operations-list">
                {recovery.snapshots.map(item => <li key={item.id}><div><strong>Snapshot #{item.id} · {item.structure_type} · {item.status}</strong><span>{item.name || "Unnamed"} · Original ID {item.structure_id} · {date(item.created_at)}</span></div>
                  <div className="operation-actions">
                    <button type="button" className="secondary-button" disabled={busy} onClick={() => void mutate(async () => {
                      const preview = await request<Record<string, unknown>>(base + "/recovery/" + item.id + "/preview",{method:"POST"});
                      setRecoveryPreview(preview);
                    }, "Recovery preview loaded.")}>Preview</button>
                    {item.status === "available" && <button type="button" className="secondary-button" disabled={busy} onClick={() => void mutate(async () => {
                      const auth = await request<{token:string;expires_at:string}>(base + "/recovery/authorize",{
                        method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({snapshot_id:item.id,expires_seconds:300})
                      });
                      setRecoveryToken(auth.token);
                      setRecoveryConfirm("");
                    }, "Recovery authorization created.")}>Authorize</button>}
                  </div>
                </li>)}
              </ul>
              {recoveryPreview && <div className="operation-preview"><h4>Recovery preview</h4><pre className="extension-json">{JSON.stringify(recoveryPreview,null,2)}</pre></div>}
              {recoveryToken && <div className="operation-confirm"><strong>One-time recovery token</strong><p>Keep this token private. It expires quickly and can only be used by your signed-in account.</p><textarea value={recoveryToken} readOnly rows={3}/><label><span>Reason</span><input value={recoveryReason} onChange={event => setRecoveryReason(event.target.value)}/></label><label><span>Type CONFIRM STRUCTURE RECOVERY</span><input value={recoveryConfirm} onChange={event => setRecoveryConfirm(event.target.value)}/></label><button type="button" className="danger-button" disabled={busy || recoveryConfirm !== "CONFIRM STRUCTURE RECOVERY"} onClick={() => void mutate(async () => {
                await request(base + "/recovery/restore",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({token:recoveryToken,reason:recoveryReason,confirmation:recoveryConfirm})});
                setRecoveryToken("");
              }, "Structure recovery queued to the bot.")}>Restore structure</button></div>}
            </section>
          )}

          {isLoadedForCurrentGuild && quarantine && capabilities?.security && (
            <section className="operations-subpanel" aria-label="Quarantine">
              <div className="operations-subheading"><div><h3>New-member quarantine</h3><p>Configure account-age screening and release active quarantine records through the live bot.</p></div></div>
              <div className="operations-health"><span>Enabled: {quarantine.settings.enabled ? "yes" : "no"}</span><span>Role: {quarantine.settings.role_id ?? "not set"}</span><span>Minimum age: {quarantine.settings.min_age_days ?? "—"}d</span></div>
              <form className="operations-form" onSubmit={event => {
                event.preventDefault();
                void mutate(async () => {
                  await request(base + "/security/quarantine/actions",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"configure",role_id:quarantineRole,min_age_days:Number(quarantineAge)})});
                }, "Quarantine configuration queued to the bot.");
              }}>
                <label><span>Quarantine role ID</span><input value={quarantineRole} onChange={event=>setQuarantineRole(event.target.value)} required /></label>
                <label><span>Minimum account age (days)</span><input type="number" min="1" max="365" value={quarantineAge} onChange={event=>setQuarantineAge(event.target.value)} required /></label>
                <button className="secondary-button" type="submit" disabled={busy}>Configure</button>
                <button className="secondary-button" type="button" disabled={busy} onClick={()=>void mutate(async()=>{await request(base+"/security/quarantine/actions",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"disable"})});},"Quarantine disable queued.")}>Disable</button>
              </form>
              <ul className="operations-list">{quarantine.records.map(item=><li key={item.id}><div><strong>Member {item.user_id} · {item.status}</strong><span>Role {item.role_id} · {date(item.created_at)}</span></div>
                <div className="operation-actions"><button type="button" className="secondary-button" disabled={busy} onClick={()=>void mutate(async()=>{await request(base+"/security/quarantine/actions",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"release",target_user_id:item.user_id})});},"Quarantine release queued.")}>Release</button></div>
              </li>)}</ul>
            </section>
          )}

          {isLoadedForCurrentGuild && audit && capabilities?.audit_view && (
            <section className="operations-subpanel" aria-label="Audit notification operations">
              <div className="operations-subheading"><div><h3>Audit notification operations</h3><p>Manage delivery destination, retention and failed notification recovery without exposing serialized audit payloads.</p></div></div>
              <div className="operations-health" aria-label="Audit queue statistics">
                <span>Pending: {audit.stats.statuses.pending ?? 0}</span>
                <span>Processing: {audit.stats.statuses.processing ?? 0}</span>
                <span>Failed: {audit.stats.statuses.failed ?? 0}</span>
                <span>Delivered: {audit.stats.statuses.delivered ?? 0}</span>
                <span>Total: {audit.stats.total}</span>
                <span>Retention: {audit.settings.retention_days}d</span>
                <span>Alerting: {audit.settings.reliability_alerts_enabled ? "on" : "off"}</span>
                <span>Alert reservation: {audit.settings.reliability_reservation.state}{typeof audit.settings.reliability_reservation.age_seconds === "number" ? ` · ${audit.settings.reliability_reservation.age_seconds}s / ${audit.settings.reliability_reservation.lease_seconds}s lease` : ""}</span>
              </div>
              <div className="operations-health" aria-label="Audit reliability diagnostics">
                <span>Failure rate: {audit.stats.failure_rate_percent}%</span>
                <span>Oldest pending: {duration(audit.stats.pending_age_seconds)}</span>
                <span>Oldest processing: {duration(audit.stats.processing_age_seconds)}</span>
                <span>Reliability alerts: {audit.stats.alerts.length ? audit.stats.alerts.join(", ") : "none"}</span>
              </div>
              {Object.keys(audit.stats.failures).length > 0 && <div className="operations-health" aria-label="Top failure categories">
                {Object.entries(audit.stats.failures)
                  .sort(([leftKey, leftCount], [rightKey, rightCount]) => rightCount - leftCount || leftKey.localeCompare(rightKey))
                  .map(([category, count]) => <span key={category}>{category}: {count}</span>)}
              </div>}
              {Object.keys(audit.stats.attempts).length > 0 && <div className="operations-health" aria-label="Notification attempt outcomes">
                {Object.entries(audit.stats.attempts)
                  .sort(([leftKey, leftCount], [rightKey, rightCount]) => rightCount - leftCount || leftKey.localeCompare(rightKey))
                  .map(([outcome, count]) => <span key={outcome}>{outcome}: {count}</span>)}
              </div>}
              {capabilities.audit_manage && <>
                <form className="operations-form" onSubmit={event => {
                  event.preventDefault();
                  void mutate(async()=>{
                    await request(base+"/audit/settings",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({log_channel_id:auditChannel.trim()||null,enabled:audit.settings.enabled,retention_days:Number(retentionDays)})});
                  },"Audit settings saved.");
                }}>
                  <label><span>Audit log channel ID</span><input aria-label="Audit log channel ID" value={auditChannel} onChange={event=>setAuditChannel(event.target.value)} /></label>
                  <label><span>Retention days (0 disables)</span><input type="number" min="0" max="3650" value={retentionDays} onChange={event=>setRetentionDays(event.target.value)}/></label>
                  <button type="submit" className="secondary-button" disabled={busy}>Save audit settings</button>
                </form>
                <form className="operations-form" aria-label="Reliability alert settings" onSubmit={event => {
                  event.preventDefault();
                  void mutate(async()=>{
                    await request(base+"/audit/settings",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({
                      enabled:audit.settings.enabled,
                      reliability_alerts_enabled:reliabilityAlertsEnabled,
                      reliability_cooldown_seconds:Number(reliabilityCooldownSeconds)
                    })});
                  },"Reliability alert settings saved.");
                }}>
                  <label className="operations-wide"><span>Enable reliability alerts</span><input type="checkbox" checked={reliabilityAlertsEnabled} onChange={event=>setReliabilityAlertsEnabled(event.target.checked)} /></label>
                  <label><span>Alert cooldown (seconds)</span><input type="number" min="60" max="86400" step="1" required value={reliabilityCooldownSeconds} onChange={event=>setReliabilityCooldownSeconds(event.target.value)} /></label>
                  <p className="muted">Cooldown must be between 60 seconds and 24 hours. Alerts require audit notifications enabled and an audit log channel. A changed alert fingerprint can still trigger before the cooldown.</p>
                  <button type="submit" className="secondary-button" disabled={busy}>Save reliability alert settings</button>
                </form>
              </>}
              {audit.failed.length ? <ul className="operations-list">{audit.failed.map(item=><li key={item.id}>
                <div><strong>Notification #{item.id} · {item.failure ?? "failed"}</strong><span>Channel {item.channel_id} · Attempts {item.attempts} · {date(item.created_at)}</span></div>
                <div className="operation-actions">
                  <button type="button" className="secondary-button" aria-label={`View delivery attempts for notification ${item.id}`}
                    aria-expanded={auditDiagnosticsOpenId === item.id} disabled={auditDiagnosticsLoadingId !== null}
                    onClick={()=>void toggleAuditNotificationDiagnostics(item.id)}>
                    {auditDiagnosticsOpenId === item.id ? "Hide attempts" : auditDiagnosticsLoadingId === item.id ? "Loading attempts…" : "View attempts"}
                  </button>
                  {capabilities.audit_manage && <button type="button" className="secondary-button" aria-label={`Retry audit notification ${item.id}`} disabled={busy} onClick={()=>void mutate(async()=>{await request(base+"/audit/notifications/"+item.id+"/retry",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({confirmation:"I_CONFIRM_AUDIT_RETRY"})});},"Audit notification requeued.")}>Retry</button>}
                </div>
                {auditDiagnosticsOpenId === item.id && <div className="operations-subpanel" aria-label={`Delivery diagnostics for notification ${item.id}`}>
                  {auditDiagnosticsLoadingId === item.id && <p role="status" className="muted">Loading delivery attempts…</p>}
                  {auditDiagnosticsError && <p role="alert" className="error">{auditDiagnosticsError}</p>}
                  {auditDiagnosticsById[item.id] && <>
                    <p>Current status: {auditDiagnosticsById[item.id].status} · Available: {date(auditDiagnosticsById[item.id].available_at)}</p>
                    {auditDiagnosticsById[item.id].history.length ? <ul className="operations-list">
                      {auditDiagnosticsById[item.id].history.map(attempt=><li key={attempt.id}><div>
                        <strong>Attempt {attempt.attempt_number} · {attempt.outcome}</strong>
                        <span>{attempt.failure_category ?? "No failure category"} · Started {date(attempt.started_at)} · Finished {date(attempt.finished_at)}</span>
                        {attempt.retry_delay_seconds !== null && <small>Retry delay: {attempt.retry_delay_seconds}s</small>}
                      </div></li>)}
                    </ul> : <p className="empty-state">No delivery attempts recorded.</p>}
                  </>}
                </div>}
              </li>)}</ul> : <p className="empty-state">No failed audit notifications require recovery.</p>}
            </section>
          )}

          {isLoadedForCurrentGuild && moderationPolicies && (capabilities?.warning_policy || capabilities?.mute_role || capabilities?.blacklist) && (
            <section className="operations-subpanel" aria-label="Moderation policy controls">
              <div className="operations-subheading"><div><h3>Moderation policy & blacklist</h3><p>Configure warning escalation, the role-based mute role, and the join blacklist.</p></div></div>
              {capabilities.warning_policy && <form className="operations-form" onSubmit={event => {
                event.preventDefault();
                void mutate(async()=>{
                  await request(base+"/moderation/warning-policy",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({
                    enabled: moderationPolicies.warning_policy.enabled, threshold:Number(policyThreshold),
                    window_days:Number(policyWindow), timeout_minutes:Number(policyTimeout)
                  })});
                },"Warning escalation policy queued to the bot.");
              }}>
                <label><span>Warning threshold</span><input type="number" min="2" max="10" value={policyThreshold} onChange={event=>setPolicyThreshold(event.target.value)} /></label>
                <label><span>Window days</span><input type="number" min="1" max="90" value={policyWindow} onChange={event=>setPolicyWindow(event.target.value)} /></label>
                <label><span>Escalation timeout (minutes)</span><input type="number" min="1" max="40320" value={policyTimeout} onChange={event=>setPolicyTimeout(event.target.value)} /></label>
                <button type="submit" className="secondary-button" disabled={busy}>Save warning policy</button>
              </form>}
              {capabilities.mute_role && <form className="operations-form" onSubmit={event => {
                event.preventDefault();
                void mutate(async()=>{ await request(base+"/moderation/mute-role",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({role_id:muteRoleId})}); },"Mute-role configuration queued to the bot.");
              }}>
                <label><span>Mute role ID</span><input value={muteRoleId} onChange={event=>setMuteRoleId(event.target.value)} required /></label>
                <button type="submit" className="secondary-button" disabled={busy}>Set mute role</button>
                <span className="guild-count">Current: {moderationPolicies.mute_role_id ?? "not configured"}</span>
              </form>}
              {capabilities.blacklist && <form className="operations-form" onSubmit={event => {
                event.preventDefault();
                void mutate(async()=>{ await request(base+"/moderation/blacklist",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({user_id:blacklistUser,reason:blacklistReason})}); },"Member added to moderation blacklist.");
              }}>
                <label><span>Member ID</span><input value={blacklistUser} onChange={event=>setBlacklistUser(event.target.value)} required /></label>
                <label><span>Reason</span><input value={blacklistReason} onChange={event=>setBlacklistReason(event.target.value)} required /></label>
                <button type="submit" className="secondary-button" disabled={busy}>Add to blacklist</button>
              </form>}
              {moderationPolicies.blacklist.length > 0 && <ul className="operations-list">
                {moderationPolicies.blacklist.map(item=><li key={item.id}><div><strong>{item.user_id}</strong><span>{item.reason} · {date(item.created_at)}</span></div>{capabilities.blacklist && <button type="button" className="danger-button" disabled={busy} onClick={()=>void mutate(async()=>{await request(base+"/moderation/blacklist?user_id="+encodeURIComponent(item.user_id),{method:"DELETE"});},"Blacklist entry removed.")}>Remove</button>}</li>)}
              </ul>}
            </section>
          )}
          {isLoadedForCurrentGuild && allowlist && capabilities?.allowlist && (
            <section className="operations-subpanel" aria-label="Security allowlist">
              <div className="operations-subheading"><div><h3>Security allowlist</h3><p>Exclude trusted members from security detections.</p></div></div>
              <form className="operations-form" onSubmit={event=>{event.preventDefault();void mutate(async()=>{await request(base+"/security/allowlist",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({user_id:allowlistUser,reason:allowlistReason})});},"Member added to security allowlist.");}}>
                <label><span>Member ID</span><input value={allowlistUser} onChange={event=>setAllowlistUser(event.target.value)} required /></label>
                <label><span>Reason</span><input value={allowlistReason} onChange={event=>setAllowlistReason(event.target.value)} /></label>
                <button type="submit" className="secondary-button" disabled={busy}>Add allowlist member</button>
              </form>
              <ul className="operations-list">{allowlist.members.map(item=><li key={item.id}><div><strong>{item.user_id}</strong><span>{item.reason || "No reason"} · {date(item.created_at)}</span></div><button type="button" className="danger-button" disabled={busy} onClick={()=>void mutate(async()=>{await request(base+"/security/allowlist?user_id="+encodeURIComponent(item.user_id),{method:"DELETE"});},"Allowlist member removed.")}>Remove</button></li>)}</ul>
            </section>
          )}

          {isLoadedForCurrentGuild && voiceRuntime && capabilities?.voice && (
            <section className="operations-subpanel" aria-label="Voice support">
              <div className="operations-subheading"><div><h3>Voice support</h3><p>Inspect the worker voice runtime and queue the same two-second DAVE/Opus loopback test used by the bot command.</p></div></div>
              <pre className="extension-json">{JSON.stringify(voiceRuntime,null,2)}</pre>
              <form className="operations-form" onSubmit={event => {
                event.preventDefault();
                void mutate(async()=>{
                  await request(base+"/voice/test",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({channel_id:voiceChannel})});
                },"Voice test queued to the bot.");
              }}>
                <label><span>Voice channel ID</span><input value={voiceChannel} onChange={event=>setVoiceChannel(event.target.value)} required /></label>
                <button className="secondary-button" type="submit" disabled={busy}>Run voice test</button>
              </form>
            </section>
          )}

          {isLoadedForCurrentGuild && jobs.length > 0 && (
            <section className="operations-subpanel" aria-label="Extended bot job queue">
              <div className="operations-subheading"><div><h3>Extended bot job queue</h3><p>Live status for poll, giveaway, role, recovery, security and voice actions queued from this dashboard.</p></div><span className="guild-count">{jobs.length} JOBS</span></div>
              <ul className="operations-list">
                {jobs.slice(0,20).map(job => <li key={job.id}><div><strong>#{job.id} · {job.job_type.replaceAll("_"," ")} · {job.status.replaceAll("_"," ")}</strong><span>{date(job.run_at)} · Attempts {job.attempts}/{job.max_attempts}</span>{job.last_error && <small className="operation-bad">{job.last_error}</small>}</div></li>)}
              </ul>
            </section>
          )}
          {isLoadedForCurrentGuild && modStats && modStats.rows.length > 0 && (
            <section className="operations-subpanel" aria-label="Moderation statistics">
              <div className="operations-subheading"><div><h3>Moderation statistics</h3><p>Completed and partial actions grouped by moderator and action.</p></div><span className="guild-count">{modStats.rows.length} ROWS</span></div>
              <ul className="operations-list">{modStats.rows.slice(0,30).map(row=><li key={row.moderator_user_id+"-"+row.action}><div><strong>{row.action.toUpperCase()} · {row.count}</strong><span>Moderator {row.moderator_user_id} · Last {date(row.last_action_at)}</span></div></li>)}</ul>
            </section>
          )}
          {error && <p className="error" role="alert">{error}</p>}
          {notice && <p className="operation-good" role="status">{notice}</p>}
          <button type="button" className="secondary-button" disabled={busy} onClick={()=>{setLoaded(false);setNotice("");}}>Refresh extended controls</button>
        </div>
      )}
    </section>
  );
}
