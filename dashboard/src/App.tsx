import { useEffect, useRef, useState, type FormEvent } from "react";
import DashboardOperations from "./DashboardOperations";
import DashboardExtensions from "./DashboardExtensions";

type DashboardUser = {
  user_id: string;
  username: string;
};

type DashboardGuild = {
  id: string;
  name: string;
  icon: string | null;
  is_owner: boolean;
  can_manage: boolean;
};

type DashboardGuildOverview = {
  guild: DashboardGuild;
  configuration: { configured: boolean; enabled: boolean | null };
  can_manage_settings: boolean;
  can_view_audit: boolean;
  can_manage_automod: boolean;
  can_manage_rbac: boolean;
  can_manage_backups?: boolean;
  can_manage_automation?: boolean;
  can_schedule_automation?: boolean;
  can_request_scheduled_jobs?: boolean;
  can_approve_scheduled_jobs?: boolean;
  can_request_massban?: boolean;
  can_review_massban?: boolean;
  can_execute_massban?: boolean;
  can_bypass_massban?: boolean;
  can_view_case_notes?: boolean;
  can_add_case_notes?: boolean;
  can_moderate_warn?: boolean;
  can_moderate_timeout?: boolean;
  can_moderate_kick?: boolean;
  can_moderate_ban?: boolean;
  can_moderate_softban?: boolean;
  can_manage_discord_roles?: boolean;
  permission_catalog?: string[];
  roles?: DashboardRole[] | null;
  security?: DashboardSecuritySettings | null;
  automod?: DashboardAutoModSettings | null;
  automod_rules?: DashboardAutoModRule[] | null;
  audit?: { events: DashboardAuditEvent[]; next_cursor: number | null } | null;
};

type DashboardRole = {
  id: number;
  name: string;
  priority: number;
  is_system: boolean;
  permissions: string[];
  member_count: number;
  members: string[];
};

type DashboardAutoModRule = { id: number; rule_type: "keyword" | "domain"; value: string; enabled: boolean; };

type DashboardAutoModSettings = {
  enabled: boolean;
  spam_threshold: number;
  spam_window_seconds: number;
  mention_limit: number;
  emoji_limit: number;
  max_attachments: number;
  block_links: boolean;
  block_invites: boolean;
};

type DashboardSecuritySettings = {
  raid_enabled: boolean;
  raid_join_threshold: number;
  raid_window_seconds: number;
  anti_nuke_enabled: boolean;
  nuke_action_threshold: number;
  nuke_window_seconds: number;
  honeypot_channel_id: string | null;
  alert_channel_id: string | null;
};

function normalizeHistoryCursor(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0 ? value : null;
}

function normalizeAuditSnowflake(value: string): string | null {
  const normalized = value.trim().replace(/^0+/, "");
  if (!normalized) return value.trim() ? null : "";
  if (!/^\d{1,19}$/.test(normalized) ||
      (normalized.length === 19 && normalized > "9223372036854775807")) return null;
  return normalized;
}

type DashboardModerationCase = { id: number; case_number: number; target_user_id: string; moderator_user_id: string; action: string; reason: string; status: string; duration_seconds: number | null; created_at: string | null; expires_at: string | null; updated_at: string | null; };

type DashboardAuditEvent = {
  id: number;
  event_type: string;
  actor_id: string | null;
  target_id: string | null;
  details: Record<string, unknown>;
  created_at: string | null;
};

function normalizeGuildSearch(value: string): string {
  return value.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").trim().toLocaleLowerCase();
}

function getAuditTimestamp(value: string | null): { label: string; dateTime?: string } {
  if (!value) return { label: "Unknown time" };
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return { label: "Unknown time" };
  return { label: date.toLocaleString(), dateTime: date.toISOString() };
}

function formatModerationExpiry(value: string | null): string {
  if (value === null) return "No expiry";
  const timestamp = getAuditTimestamp(value);
  return timestamp.dateTime ? timestamp.label : "Unknown";
}

function formatModerationDuration(seconds: number | null): string {
  if (seconds === null) return "Not timed";
  if (!Number.isFinite(seconds) || seconds < 0) return "Unknown";
  if (seconds < 60) return `${Math.floor(seconds)}s`;
  const units: Array<[number, string]> = [[86400, "d"], [3600, "h"], [60, "m"]];
  let remaining = Math.floor(seconds);
  const parts: string[] = [];
  for (const [size, label] of units) {
    const count = Math.floor(remaining / size);
    if (count > 0) {
      parts.push(`${count}${label}`);
      remaining %= size;
    }
    if (parts.length === 2) break;
  }
  if (!parts.length && remaining > 0) parts.push(`${remaining}s`);
  return parts.join(" ");
}

function GuildAvatar({ guild }: { guild: DashboardGuild }) {
  const [imageFailed, setImageFailed] = useState(false);
  if (!guild.icon || imageFailed) {
    return <span className="guild-avatar" aria-hidden="true">{guild.name.slice(0, 1).toUpperCase()}</span>;
  }
  return (
    <img
      className="guild-avatar guild-avatar-image"
      src={`https://cdn.discordapp.com/icons/${guild.id}/${guild.icon}.png?size=96`}
      alt=""
      loading="lazy"
      decoding="async"
      onError={() => setImageFailed(true)}
    />
  );
}

export default function App() {
  const authErrorCode = new URLSearchParams(window.location.search).get("auth_error");
  const authErrorMessages: Record<string, string> = {
    oauth_denied: "You cancelled Discord sign-in. You can try again whenever you are ready.",
    invalid_state: "This sign-in request could not be verified. Please start again.",
    expired_state: "This sign-in request expired. Please start again.",
    session_store_unavailable: "We could not finish sign-in because session storage is temporarily unavailable. Please try again shortly.",
    oauth_failed: "Discord sign-in could not be completed. Please try again."
  };
  const authNotice = authErrorCode ? authErrorMessages[authErrorCode] ?? "" : "";
  const [user, setUser] = useState<DashboardUser | null>(null);
  const [guilds, setGuilds] = useState<DashboardGuild[]>([]);
  const [guildSearch, setGuildSearch] = useState("");
  const [guildsRefreshing, setGuildsRefreshing] = useState(false);
  const [copiedGuildId, setCopiedGuildId] = useState(false);
  const [selectedGuildId, setSelectedGuildId] = useState<string | null>(null);
  const [selectedOverview, setSelectedOverview] = useState<DashboardGuildOverview | null>(null);
  const [securityDraft, setSecurityDraft] = useState<DashboardSecuritySettings | null>(null);
  const [securitySaving, setSecuritySaving] = useState(false);
  const [securityError, setSecurityError] = useState("");
  const [automodDraft, setAutomodDraft] = useState<DashboardAutoModSettings | null>(null);
  const [automodSaving, setAutomodSaving] = useState(false);
  const [automodError, setAutomodError] = useState("");
  const [automodRules, setAutomodRules] = useState<DashboardAutoModRule[]>([]);
  const [automodRuleType, setAutomodRuleType] = useState<DashboardAutoModRule["rule_type"]>("keyword");
  const [automodRuleValue, setAutomodRuleValue] = useState("");
  const [automodRuleSearch, setAutomodRuleSearch] = useState("");
  const [automodRuleFilter, setAutomodRuleFilter] = useState<"all" | DashboardAutoModRule["rule_type"]>("all");
  const [automodRuleStatusFilter, setAutomodRuleStatusFilter] = useState<"all" | "enabled" | "disabled">("all");
  const [automodRulesBusy, setAutomodRulesBusy] = useState(false);
  const [automodRulesError, setAutomodRulesError] = useState("");
  const [rbacBusy, setRbacBusy] = useState(false);
  const [rbacError, setRbacError] = useState("");
  const [newRoleName, setNewRoleName] = useState("");
  const [newRolePriority, setNewRolePriority] = useState(10);
  const [rolePermissionDrafts, setRolePermissionDrafts] = useState<Record<number, string>>({});
  const [roleMemberDrafts, setRoleMemberDrafts] = useState<Record<number, string>>({});
  const [auditEvents, setAuditEvents] = useState<DashboardAuditEvent[]>([]);
  const [moderationCases, setModerationCases] = useState<DashboardModerationCase[]>([]);
  const [moderationHasLoaded, setModerationHasLoaded] = useState(false);
  const [moderationCursor, setModerationCursor] = useState<number | null>(null);
  const [moderationLoading, setModerationLoading] = useState(false);
  const [moderationError, setModerationError] = useState("");
  const [copiedModerationCaseId, setCopiedModerationCaseId] = useState<number | null>(null);
  const [moderationActionFilter, setModerationActionFilter] = useState("");
  const [moderationStatusFilter, setModerationStatusFilter] = useState("");
  const [moderationTargetFilter, setModerationTargetFilter] = useState("");
  const [auditAppliedFilters, setAuditAppliedFilters] = useState("");
  const [auditCursor, setAuditCursor] = useState<number | null>(null);
  const [auditLoading, setAuditLoading] = useState(false);
  const [auditError, setAuditError] = useState("");
  const [copiedAuditEventId, setCopiedAuditEventId] = useState<number | null>(null);
  const [auditEventType, setAuditEventType] = useState("");
  const [auditActorId, setAuditActorId] = useState("");
  const [auditTargetId, setAuditTargetId] = useState("");
  const [auditFrom, setAuditFrom] = useState("");
  const [auditTo, setAuditTo] = useState("");
  const [overviewLoading, setOverviewLoading] = useState(false);
  const [settingsBusy, setSettingsBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const selectionRequestId = useRef(0);
  const selectedGuildIdRef = useRef(selectedGuildId);
  selectedGuildIdRef.current = selectedGuildId;
  const auditFromRef = useRef(auditFrom);
  auditFromRef.current = auditFrom;

  useEffect(() => {
    if (moderationError.startsWith("Target ID")) {
      document.getElementById("moderation-target-id")?.focus();
    }
  }, [moderationError]);

  useEffect(() => {
    const invalidInputId = auditError.startsWith("Actor ID") ? "audit-actor-id"
      : auditError.startsWith("Target ID") ? "audit-target-id"
      : auditError.startsWith("The audit date range")
        ? (auditFromRef.current && Number.isNaN(new Date(auditFromRef.current).getTime()) ? "audit-from-date" : "audit-to-date")
        : null;
    if (invalidInputId) document.getElementById(invalidInputId)?.focus();
  }, [auditError]);

  useEffect(() => {
    const controller = new AbortController();
    async function loadDashboard() {
      let requestTimedOut = false;
      const timeout = window.setTimeout(() => {
        requestTimedOut = true;
        controller.abort();
      }, 15000);
      try {
        const response = await fetch("/api/v1/me", {
          credentials: "same-origin",
          signal: controller.signal
        });
        if (response.status === 401) return;
        if (!response.ok) throw new Error("The dashboard could not verify your session.");
        const profile = (await response.json()) as DashboardUser;
        setUser(profile);

        const guildResponse = await fetch("/api/v1/guilds", {
          credentials: "same-origin",
          signal: controller.signal
        });
        if (!guildResponse.ok) throw new Error("Your server list is temporarily unavailable.");
        const guildPayload = (await guildResponse.json()) as { guilds?: DashboardGuild[] };
        setGuilds(Array.isArray(guildPayload.guilds) ? guildPayload.guilds : []);
      } catch (reason) {
        if (requestTimedOut) {
          setError("The dashboard request timed out. Please retry.");
        } else if (!controller.signal.aborted) {
          setError(reason instanceof Error ? reason.message : "An unexpected error occurred.");
        }
      } finally {
        window.clearTimeout(timeout);
        if (!controller.signal.aborted || requestTimedOut) setLoading(false);
      }
    }
    void loadDashboard();
    return () => controller.abort();
  }, []);

  useEffect(() => () => {
    selectionRequestId.current += 1;
  }, []);

  async function copyGuildId() {
    if (!selectedOverview?.guild.id) return;
    try {
      await navigator.clipboard.writeText(selectedOverview.guild.id);
      setCopiedGuildId(true);
      window.setTimeout(() => setCopiedGuildId(false), 1800);
    } catch {
      setError("The server ID could not be copied.");
    }
  }

  async function refreshGuilds() {
    const selectionRequestIdAtStart = selectionRequestId.current;
    setGuildsRefreshing(true);
    setError("");
    try {
      const response = await fetch("/api/v1/guilds", { credentials: "same-origin" });
      if (response.status === 401) {
        selectionRequestId.current += 1;
        setUser(null);
        setGuilds([]);
        setSelectedGuildId(null);
        setSelectedOverview(null);
        setOverviewLoading(false);
        return;
      }
      if (!response.ok) throw new Error("Your server list is temporarily unavailable.");
      const payload = (await response.json()) as { guilds?: DashboardGuild[] };
      const nextGuilds = Array.isArray(payload.guilds) ? payload.guilds : [];
      setGuilds(nextGuilds);
      const currentSelectedGuildId = selectedGuildIdRef.current;
      if (currentSelectedGuildId && nextGuilds.some((guild) => guild.id === currentSelectedGuildId)) {
        // Do not restore the selection captured by an older render if the user
        // selected another server while the refresh request was in flight.
        if (selectionRequestIdAtStart === selectionRequestId.current) {
          await selectGuild(currentSelectedGuildId);
        }
      } else if (currentSelectedGuildId) {
        selectionRequestId.current += 1;
        setSelectedGuildId(null);
        setSelectedOverview(null);
        setOverviewLoading(false);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "An unexpected error occurred.");
    } finally {
      setGuildsRefreshing(false);
    }
  }

  async function selectGuild(guildId: string) {
    const requestId = ++selectionRequestId.current;
    setSelectedGuildId(guildId);
    setSelectedOverview(null);
    setOverviewLoading(true);
    setSettingsBusy(false);
    setSecuritySaving(false);
    setAutomodSaving(false);
    setRbacBusy(false);
    setAuditLoading(false);
    setModerationCases([]);
    setModerationHasLoaded(false);
    setModerationCursor(null);
    setModerationLoading(false);
    setModerationError("");
    setCopiedModerationCaseId(null);
    setModerationActionFilter("");
    setModerationStatusFilter("");
    setModerationTargetFilter("");
    setAuditAppliedFilters("");
    setAuditCursor(null);
    setError("");
    try {
      const response = await fetch(
        `/api/v1/guilds/${encodeURIComponent(guildId)}/workspace`,
        { credentials: "same-origin" }
      );
      if (requestId !== selectionRequestId.current) return;
      if (response.status === 404) throw new Error("You no longer have management access to this server.");
      if (!response.ok) throw new Error("Server workspace is temporarily unavailable.");
      const workspace = (await response.json()) as DashboardGuildOverview;
      if (requestId !== selectionRequestId.current) return;
      setSelectedOverview(workspace);
      setSecurityError("");
      setAutomodError("");
      setAutomodRulesError("");
      setAutomodRuleValue("");
      setAutomodRuleSearch("");
      setAutomodRuleFilter("all");
      setAutomodRuleStatusFilter("all");
      setAutomodRules(workspace.can_manage_automod && Array.isArray(workspace.automod_rules) ? workspace.automod_rules : []);
      setRbacError("");
      setNewRoleName("");
      setNewRolePriority(10);
      setRolePermissionDrafts({});
      setRoleMemberDrafts({});
      setAuditError("");
      setAuditEventType("");
      setAuditActorId("");
      setAuditTargetId("");
      setAuditFrom("");
      setAuditTo("");
      setSecurityDraft(workspace.can_manage_settings ? workspace.security ?? null : null);
      setAutomodDraft(workspace.can_manage_automod ? workspace.automod ?? null : null);
      setAuditEvents(workspace.can_view_audit && Array.isArray(workspace.audit?.events) ? workspace.audit.events : []);
      setAuditCursor(workspace.can_view_audit ? normalizeHistoryCursor(workspace.audit?.next_cursor) : null);
    } catch (reason) {
      if (requestId === selectionRequestId.current) {
        setError(reason instanceof Error ? reason.message : "An unexpected error occurred.");
      }
    } finally {
      if (requestId === selectionRequestId.current) setOverviewLoading(false);
    }
  }

  async function createDashboardRole(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedGuildId || !selectedOverview?.can_manage_rbac || !newRoleName.trim()) return;
    const requestId = selectionRequestId.current;
    setRbacBusy(true);
    setRbacError("");
    try {
      const response = await fetch(
        `/api/v1/guilds/${encodeURIComponent(selectedGuildId)}/rbac/roles`,
        {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: newRoleName, priority: newRolePriority })
        }
      );
      if (!response.ok) throw new Error("The role could not be created.");
      const role = (await response.json()) as Omit<DashboardRole, "permissions" | "member_count">;
      if (requestId !== selectionRequestId.current) return;
      setSelectedOverview((current) => current ? {
        ...current,
        roles: [...(current.roles ?? []), { ...role, permissions: [], member_count: 0, members: [] }]
      } : current);
      setNewRoleName("");
    } catch (reason) {
      if (requestId === selectionRequestId.current) {
        setRbacError(reason instanceof Error ? reason.message : "The role could not be created.");
      }
    } finally {
      if (requestId === selectionRequestId.current) setRbacBusy(false);
    }
  }

  async function changeDashboardRolePermission(role: DashboardRole, permission: string, enabled: boolean) {
    if (!selectedGuildId || !selectedOverview?.can_manage_rbac) return;
    const requestId = selectionRequestId.current;
    const guildId = selectedGuildId;
    setRbacBusy(true);
    setRbacError("");
    try {
      const response = await fetch(
        `/api/v1/guilds/${encodeURIComponent(guildId)}/rbac/roles/${role.id}/permissions`,
        {
          method: "PATCH",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ permission, enabled })
        }
      );
      if (!response.ok) throw new Error("The role permission could not be updated.");
      if (requestId !== selectionRequestId.current) return;
      setSelectedOverview((current) => current ? {
        ...current,
        roles: (current.roles ?? []).map((item) => item.id !== role.id ? item : {
          ...item,
          permissions: enabled
            ? [...new Set([...(item.permissions ?? []), permission])].sort()
            : (item.permissions ?? []).filter((value) => value !== permission)
        })
      } : current);
      if (enabled) {
        setRolePermissionDrafts((current) => ({ ...current, [role.id]: "" }));
      }
    } catch (reason) {
      if (requestId === selectionRequestId.current) {
        setRbacError(reason instanceof Error ? reason.message : "The role permission could not be updated.");
      }
    } finally {
      if (requestId === selectionRequestId.current) setRbacBusy(false);
    }
  }

  async function assignDashboardRoleMember(role: DashboardRole) {
    if (!selectedGuildId || !selectedOverview?.can_manage_rbac) return;
    const userId = roleMemberDrafts[role.id]?.trim() ?? "";
    if (!/^\d{1,19}$/.test(userId) || /^0+$/.test(userId) || (userId.length === 19 && userId > "9223372036854775807")) {
      setRbacError("Enter a valid Discord user ID.");
      return;
    }
    const requestId = selectionRequestId.current;
    const guildId = selectedGuildId;
    setRbacBusy(true);
    setRbacError("");
    try {
      const response = await fetch(
        `/api/v1/guilds/${encodeURIComponent(guildId)}/rbac/roles/${role.id}/members/${userId}`,
        { method: "POST", credentials: "same-origin" }
      );
      if (!response.ok) throw new Error("The member could not be assigned to this role.");
      if (requestId !== selectionRequestId.current) return;
      setSelectedOverview((current) => current ? {
        ...current,
        roles: (current.roles ?? []).map((item) => item.id !== role.id ? item : {
          ...item,
          members: [...new Set([...item.members, userId])].sort(),
          member_count: new Set([...item.members, userId]).size
        })
      } : current);
      setRoleMemberDrafts((current) => ({ ...current, [role.id]: "" }));
    } catch (reason) {
      if (requestId === selectionRequestId.current) {
        setRbacError(reason instanceof Error ? reason.message : "The member could not be assigned to this role.");
      }
    } finally {
      if (requestId === selectionRequestId.current) setRbacBusy(false);
    }
  }

  async function revokeDashboardRoleMember(role: DashboardRole, userId: string) {
    if (!selectedGuildId || !selectedOverview?.can_manage_rbac) return;
    if (!window.confirm(`Remove member ${userId} from the ${role.name} role?`)) return;
    const requestId = selectionRequestId.current;
    const guildId = selectedGuildId;
    setRbacBusy(true);
    setRbacError("");
    try {
      const response = await fetch(
        `/api/v1/guilds/${encodeURIComponent(guildId)}/rbac/roles/${role.id}/members/${userId}`,
        { method: "DELETE", credentials: "same-origin" }
      );
      if (!response.ok) throw new Error("The member role could not be removed.");
      if (requestId !== selectionRequestId.current) return;
      setSelectedOverview((current) => current ? {
        ...current,
        roles: (current.roles ?? []).map((item) => item.id !== role.id ? item : {
          ...item,
          members: item.members.filter((memberId) => memberId !== userId),
          member_count: Math.max(0, item.member_count - (item.members.includes(userId) ? 1 : 0))
        })
      } : current);
    } catch (reason) {
      if (requestId === selectionRequestId.current) {
        setRbacError(reason instanceof Error ? reason.message : "The member role could not be removed.");
      }
    } finally {
      if (requestId === selectionRequestId.current) setRbacBusy(false);
    }
  }

  async function deleteDashboardRole(role: DashboardRole) {
    if (!selectedGuildId || !selectedOverview?.can_manage_rbac || role.is_system) return;
    if (!window.confirm(`Delete the ${role.name} role and its assignments?`)) return;
    const requestId = selectionRequestId.current;
    const guildId = selectedGuildId;
    setRbacBusy(true);
    setRbacError("");
    try {
      const response = await fetch(
        `/api/v1/guilds/${encodeURIComponent(guildId)}/rbac/roles/${role.id}`,
        { method: "DELETE", credentials: "same-origin" }
      );
      if (!response.ok) throw new Error("The role could not be deleted.");
      if (requestId !== selectionRequestId.current) return;
      setSelectedOverview((current) => current ? {
        ...current, roles: (current.roles ?? []).filter((item) => item.id !== role.id)
      } : current);
      setRolePermissionDrafts((current) => {
        const next = { ...current };
        delete next[role.id];
        return next;
      });
    } catch (reason) {
      if (requestId === selectionRequestId.current) {
        setRbacError(reason instanceof Error ? reason.message : "The role could not be deleted.");
      }
    } finally {
      if (requestId === selectionRequestId.current) setRbacBusy(false);
    }
  }

  function updateAutoModDraft<K extends keyof DashboardAutoModSettings>(
    key: K, value: DashboardAutoModSettings[K],
  ) {
    setAutomodDraft((current) => current ? { ...current, [key]: value } : current);
  }

  async function saveAutoModSettings() {
    if (!selectedGuildId || !automodDraft) return;
    const requestId = selectionRequestId.current;
    const guildId = selectedGuildId;
    setAutomodSaving(true);
    setAutomodError("");
    try {
      const response = await fetch(
        `/api/v1/guilds/${encodeURIComponent(guildId)}/automod`,
        {
          method: "PATCH",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(automodDraft)
        }
      );
      if (!response.ok) throw new Error("AutoMod settings could not be saved.");
      const result = (await response.json()) as { settings: DashboardAutoModSettings };
      if (requestId !== selectionRequestId.current) return;
      setAutomodDraft(result.settings);
    } catch (reason) {
      if (requestId === selectionRequestId.current) {
        setAutomodError(reason instanceof Error ? reason.message : "AutoMod settings could not be saved.");
      }
    } finally {
      if (requestId === selectionRequestId.current) setAutomodSaving(false);
    }
  }


  async function createAutoModRule(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedGuildId || !selectedOverview?.can_manage_automod || !automodRuleValue.trim() || automodRulesBusy) return;
    const requestId = selectionRequestId.current, guildId = selectedGuildId;
    setAutomodRulesBusy(true); setAutomodRulesError("");
    try {
      const response = await fetch("/api/v1/guilds/" + encodeURIComponent(guildId) + "/automod/rules", {
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ rule_type: automodRuleType, value: automodRuleValue })
      });
      if (response.status === 409) throw new Error("That AutoMod rule already exists.");
      if (response.status === 422) throw new Error("Enter a valid keyword or domain.");
      if (!response.ok) throw new Error("The AutoMod rule could not be added.");
      const result = (await response.json()) as { rule: DashboardAutoModRule };
      if (requestId !== selectionRequestId.current) return;
      setAutomodRules(current => [...current, result.rule].sort((a,b) => a.rule_type.localeCompare(b.rule_type) || a.value.localeCompare(b.value)));
      setAutomodRuleValue("");
    } catch (reason) {
      if (requestId === selectionRequestId.current) setAutomodRulesError(reason instanceof Error ? reason.message : "The AutoMod rule could not be added.");
    } finally { if (requestId === selectionRequestId.current) setAutomodRulesBusy(false); }
  }

  async function deleteAutoModRule(rule: DashboardAutoModRule) {
    if (!selectedGuildId || !selectedOverview?.can_manage_automod || automodRulesBusy) return;
    const requestId = selectionRequestId.current, guildId = selectedGuildId;
    setAutomodRulesBusy(true); setAutomodRulesError("");
    try {
      const response = await fetch("/api/v1/guilds/" + encodeURIComponent(guildId) + "/automod/rules/" + rule.id,
        { method: "DELETE", credentials: "same-origin" });
      if (response.status === 404) throw new Error("That AutoMod rule no longer exists. Refresh the server workspace.");
      if (!response.ok) throw new Error("The AutoMod rule could not be deleted.");
      if (requestId !== selectionRequestId.current) return;
      setAutomodRules(current => current.filter(item => item.id !== rule.id));
    } catch (reason) {
      if (requestId === selectionRequestId.current) setAutomodRulesError(reason instanceof Error ? reason.message : "The AutoMod rule could not be deleted.");
    } finally { if (requestId === selectionRequestId.current) setAutomodRulesBusy(false); }
  }


  async function setAutoModRuleEnabled(rule: DashboardAutoModRule, enabled: boolean) {
    if (!selectedGuildId || !selectedOverview?.can_manage_automod || automodRulesBusy || rule.enabled === enabled) return;
    const requestId = selectionRequestId.current, guildId = selectedGuildId;
    setAutomodRulesBusy(true); setAutomodRulesError("");
    try {
      const response = await fetch("/api/v1/guilds/" + encodeURIComponent(guildId) + "/automod/rules/" + rule.id, {
        method: "PATCH", credentials: "same-origin", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled })
      });
      if (response.status === 404) throw new Error("That AutoMod rule no longer exists. Refresh the server workspace.");
      if (!response.ok) throw new Error("The AutoMod rule could not be updated.");
      const result = (await response.json()) as { rule: DashboardAutoModRule };
      if (requestId !== selectionRequestId.current) return;
      setAutomodRules(current => current.map(item => item.id === rule.id ? result.rule : item));
    } catch (reason) {
      if (requestId === selectionRequestId.current) setAutomodRulesError(reason instanceof Error ? reason.message : "The AutoMod rule could not be updated.");
    } finally { if (requestId === selectionRequestId.current) setAutomodRulesBusy(false); }
  }

  function updateSecurityDraft<K extends keyof DashboardSecuritySettings>(
    key: K, value: DashboardSecuritySettings[K],
  ) {
    setSecurityDraft((current) => current ? { ...current, [key]: value } : current);
  }

  async function saveSecuritySettings() {
    if (!selectedGuildId || !securityDraft) return;
    const requestId = selectionRequestId.current;
    const guildId = selectedGuildId;
    setSecuritySaving(true);
    setSecurityError("");
    try {
      const response = await fetch(
        `/api/v1/guilds/${encodeURIComponent(guildId)}/security`,
        {
          method: "PATCH",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(securityDraft)
        }
      );
      if (!response.ok) throw new Error("Security settings could not be saved.");
      const result = (await response.json()) as { settings: DashboardSecuritySettings };
      if (requestId !== selectionRequestId.current) return;
      setSecurityDraft(result.settings);
    } catch (reason) {
      if (requestId === selectionRequestId.current) {
        setSecurityError(reason instanceof Error ? reason.message : "Security settings could not be saved.");
      }
    } finally {
      if (requestId === selectionRequestId.current) setSecuritySaving(false);
    }
  }

  function appendAuditSnowflakeFilters(query: URLSearchParams): boolean {
    const actor = normalizeAuditSnowflake(auditActorId);
    const target = normalizeAuditSnowflake(auditTargetId);
    if (actor === null) {
      setAuditError("Actor ID must be a valid Discord snowflake.");
      return false;
    }
    if (target === null) {
      setAuditError("Target ID must be a valid Discord snowflake.");
      return false;
    }
    if (actor) query.set("actor_id", actor);
    if (target) query.set("target_id", target);
    return true;
  }

  function appendAuditTimeFilters(query: URLSearchParams): boolean {
    const from = auditFrom ? new Date(auditFrom) : null;
    const to = auditTo ? new Date(auditTo) : null;
    if ((from && Number.isNaN(from.getTime())) || (to && Number.isNaN(to.getTime())) ||
        (from && to && from > to)) {
      setAuditError("The audit date range is invalid.");
      return false;
    }
    if (from) query.set("from", from.toISOString());
    if (to) query.set("to", to.toISOString());
    return true;
  }

  function clearAuditErrorFor(field: "actor" | "target" | "date" | "other") {
    setAuditError((current) => {
      const invalidField = current.startsWith("Actor ID") ? "actor"
        : current.startsWith("Target ID") ? "target"
        : current.startsWith("The audit date range") ? "date"
        : null;
      return invalidField && invalidField !== field ? current : "";
    });
  }

  async function applyAuditFilters() {
    if (!selectedGuildId || !selectedOverview?.can_view_audit || auditLoading) return;
    const requestId = selectionRequestId.current;
    const guildId = selectedGuildId;
    const query = new URLSearchParams({ limit: "10" });
    if (auditEventType.trim()) query.set("event_type", auditEventType.trim());
    setAuditLoading(true);
    setAuditError("");
    try {
      if (!appendAuditSnowflakeFilters(query) || !appendAuditTimeFilters(query)) return;
      const response = await fetch(
        `/api/v1/guilds/${encodeURIComponent(guildId)}/audit?${query.toString()}`,
        { credentials: "same-origin" }
      );
      if (!response.ok) throw new Error("Audit filters could not be applied.");
      const payload = (await response.json()) as { events: DashboardAuditEvent[]; next_cursor: number | null };
      if (requestId !== selectionRequestId.current) return;
      setAuditEvents(Array.isArray(payload.events) ? payload.events : []);
      setAuditCursor(normalizeHistoryCursor(payload.next_cursor));
      const appliedFilters = new URLSearchParams(query);
      appliedFilters.delete("limit");
      setAuditAppliedFilters(appliedFilters.toString());
    } catch (reason) {
      if (requestId === selectionRequestId.current) {
        setAuditError(reason instanceof Error ? reason.message : "Audit filters could not be applied.");
      }
    } finally {
      if (requestId === selectionRequestId.current) setAuditLoading(false);
    }
  }

  async function loadModerationCases(append = false) {
    if (!selectedGuildId || !selectedOverview?.can_view_audit || moderationLoading) return;
    const requestId = selectionRequestId.current;
    const query = new URLSearchParams({ limit: "10" });
    if (append && moderationCursor !== null) query.set("before_id", String(moderationCursor));
    if (moderationActionFilter) query.set("action", moderationActionFilter);
    if (moderationStatusFilter) query.set("status", moderationStatusFilter);
    const target = normalizeAuditSnowflake(moderationTargetFilter);
    if (moderationTargetFilter.trim() && target === null) { setModerationError("Target ID must be a valid Discord snowflake."); return; }
    if (target) query.set("target_id", target);
    setModerationLoading(true); setModerationError("");
    try {
      const response = await fetch("/api/v1/guilds/" + encodeURIComponent(selectedGuildId) + "/moderation/cases?" + query.toString(), { credentials: "same-origin" });
      if (!response.ok) throw new Error("Moderation case history could not be loaded.");
      const payload = await response.json() as { cases: DashboardModerationCase[]; next_cursor: number | null };
      if (requestId !== selectionRequestId.current) return;
      setModerationCases(current => {
        const seenIds = new Set<number>(append ? current.map(item => item.id) : []);
        const uniqueCases = (Array.isArray(payload.cases) ? payload.cases : []).filter(item => {
          if (seenIds.has(item.id)) return false;
          seenIds.add(item.id);
          return true;
        });
        return append ? [...current, ...uniqueCases] : uniqueCases;
      });
      setModerationHasLoaded(true);
      const nextCursor = normalizeHistoryCursor(payload.next_cursor);
      const cursorAdvances = !append || (moderationCursor !== null && nextCursor !== null && nextCursor < moderationCursor);
      setModerationCursor(cursorAdvances ? nextCursor : null);
    } catch (reason) { if (requestId === selectionRequestId.current) setModerationError(reason instanceof Error ? reason.message : "Moderation case history could not be loaded."); }
    finally { if (requestId === selectionRequestId.current) setModerationLoading(false); }
  }

  async function copyModerationCaseDetails(item: DashboardModerationCase) {
    const details = {
      case_number: item.case_number,
      action: item.action,
      status: item.status,
      target_user_id: item.target_user_id,
      moderator_user_id: item.moderator_user_id,
      reason: item.reason,
      duration_seconds: item.duration_seconds,
      created_at: item.created_at,
      expires_at: item.expires_at,
      updated_at: item.updated_at,
    };
    try {
      await navigator.clipboard.writeText(JSON.stringify(details, null, 2));
      setCopiedModerationCaseId(item.id);
      window.setTimeout(() => {
        setCopiedModerationCaseId(current => current === item.id ? null : current);
      }, 1800);
    } catch {
      setModerationError("Moderation case details could not be copied.");
    }
  }

  async function clearModerationFilters() {
    if (!selectedGuildId || !selectedOverview?.can_view_audit || moderationLoading) return;
    const requestId = selectionRequestId.current;
    const guildId = selectedGuildId;
    setModerationLoading(true);
    setModerationError("");
    try {
      const response = await fetch(`/api/v1/guilds/${encodeURIComponent(guildId)}/moderation/cases?limit=10`, { credentials: "same-origin" });
      if (!response.ok) throw new Error("Moderation case filters could not be cleared.");
      const payload = await response.json() as { cases: DashboardModerationCase[]; next_cursor: number | null };
      if (requestId !== selectionRequestId.current) return;
      setModerationActionFilter("");
      setModerationStatusFilter("");
      setModerationTargetFilter("");
      setModerationCases(Array.isArray(payload.cases) ? payload.cases : []);
      setModerationHasLoaded(true);
      setModerationCursor(normalizeHistoryCursor(payload.next_cursor));
    } catch (reason) {
      if (requestId === selectionRequestId.current) setModerationError(reason instanceof Error ? reason.message : "Moderation case filters could not be cleared.");
    } finally {
      if (requestId === selectionRequestId.current) setModerationLoading(false);
    }
  }

  async function copyAuditEventDetails(event: DashboardAuditEvent) {
    try {
      await navigator.clipboard.writeText(JSON.stringify(event.details, null, 2));
      setCopiedAuditEventId(event.id);
      window.setTimeout(() => {
        setCopiedAuditEventId((current) => current === event.id ? null : current);
      }, 1800);
    } catch {
      setAuditError("Audit details could not be copied.");
    }
  }

  async function clearAuditFilters() {
    if (!selectedGuildId || !selectedOverview?.can_view_audit || auditLoading) return;
    const requestId = selectionRequestId.current;
    const guildId = selectedGuildId;
    setAuditLoading(true);
    setAuditError("");
    try {
      const response = await fetch(
        `/api/v1/guilds/${encodeURIComponent(guildId)}/audit?limit=10`,
        { credentials: "same-origin" }
      );
      if (!response.ok) throw new Error("Audit filters could not be cleared.");
      const payload = (await response.json()) as { events: DashboardAuditEvent[]; next_cursor: number | null };
      if (requestId !== selectionRequestId.current) return;
      setAuditEventType("");
      setAuditActorId("");
      setAuditTargetId("");
      setAuditFrom("");
      setAuditTo("");
      setAuditEvents(Array.isArray(payload.events) ? payload.events : []);
      setAuditCursor(normalizeHistoryCursor(payload.next_cursor));
      setAuditAppliedFilters("");
    } catch (reason) {
      if (requestId === selectionRequestId.current) {
        setAuditError(reason instanceof Error ? reason.message : "Audit filters could not be cleared.");
      }
    } finally {
      if (requestId === selectionRequestId.current) setAuditLoading(false);
    }
  }

  async function loadMoreAuditEvents() {
    if (!selectedGuildId || auditCursor === null || auditLoading) return;
    const requestId = selectionRequestId.current;
    const guildId = selectedGuildId;
    setAuditLoading(true);
    setAuditError("");
    try {
      const query = new URLSearchParams({ limit: "10", before_id: String(auditCursor) });
      new URLSearchParams(auditAppliedFilters).forEach((value, key) => query.set(key, value));
      const response = await fetch(
        `/api/v1/guilds/${encodeURIComponent(guildId)}/audit?${query.toString()}`,
        { credentials: "same-origin" }
      );
      if (!response.ok) throw new Error("More audit history is temporarily unavailable.");
      if (requestId !== selectionRequestId.current) return;
      const payload = (await response.json()) as {
        events?: DashboardAuditEvent[];
        next_cursor?: number | null;
      };
      if (requestId !== selectionRequestId.current) return;
      setAuditEvents((current) => {
        const seenIds = new Set(current.map((event) => event.id));
        const uniqueEvents = (Array.isArray(payload.events) ? payload.events : []).filter((event) => {
          if (seenIds.has(event.id)) return false;
          seenIds.add(event.id);
          return true;
        });
        return [...current, ...uniqueEvents];
      });
      const nextCursor = normalizeHistoryCursor(payload.next_cursor);
      setAuditCursor(nextCursor !== null && nextCursor < auditCursor ? nextCursor : null);
    } catch (reason) {
      if (requestId === selectionRequestId.current) {
        setAuditError(reason instanceof Error ? reason.message : "More audit history is temporarily unavailable.");
      }
    } finally {
      if (requestId === selectionRequestId.current) setAuditLoading(false);
    }
  }

  async function toggleCalypsaAvailability() {
    if (!selectedOverview) return;
    const requestId = selectionRequestId.current;
    setSettingsBusy(true);
    setError("");
    try {
      // A null setting means no GuildSettings row exists. Initialize it enabled;
      // otherwise toggle the persisted state.
      const enabled = selectedOverview.configuration.enabled !== true;
      const response = await fetch(
        `/api/v1/guilds/${encodeURIComponent(selectedOverview.guild.id)}/settings`,
        {
          method: "PATCH",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled })
        }
      );
      if (!response.ok) throw new Error("The server setting could not be updated.");
      const result = (await response.json()) as { enabled: boolean };
      if (requestId !== selectionRequestId.current) return;
      setSelectedOverview((current) => current ? {
        ...current,
        configuration: { ...current.configuration, configured: true, enabled: result.enabled }
      } : current);
    } catch (reason) {
      if (requestId === selectionRequestId.current) {
        setError(reason instanceof Error ? reason.message : "An unexpected error occurred.");
      }
    } finally {
      if (requestId === selectionRequestId.current) setSettingsBusy(false);
    }
  }

  async function logout() {
    selectionRequestId.current += 1;
    setSettingsBusy(false);
    setSecuritySaving(false);
    setAutomodSaving(false);
    setRbacBusy(false);
    setAuditLoading(false);
    setOverviewLoading(false);
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/auth/logout", {
        method: "POST",
        credentials: "same-origin"
      });
      if (!response.ok) throw new Error("Sign out failed. Please try again.");
      setUser(null);
      setGuilds([]);
      setSelectedGuildId(null);
      setSelectedOverview(null);
      setSecurityDraft(null);
      setSecurityError("");
      setAutomodDraft(null);
      setAutomodError("");
      setRbacError("");
      setNewRoleName("");
      setNewRolePriority(10);
      setRolePermissionDrafts({});
      setRoleMemberDrafts({});
      setAuditEvents([]);
      setAuditAppliedFilters("");
      setAuditCursor(null);
      setAuditError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "An unexpected error occurred.");
    } finally {
      setBusy(false);
    }
  }

  const auditExportParams = new URLSearchParams();
  const exportActor = normalizeAuditSnowflake(auditActorId);
  const exportTarget = normalizeAuditSnowflake(auditTargetId);
  const exportFrom = auditFrom ? new Date(auditFrom) : null;
  const exportTo = auditTo ? new Date(auditTo) : null;
  const auditExportTimeValid =
    (!exportFrom || !Number.isNaN(exportFrom.getTime())) &&
    (!exportTo || !Number.isNaN(exportTo.getTime())) &&
    !(exportFrom && exportTo && exportFrom > exportTo);
  const auditExportValid = exportActor !== null && exportTarget !== null && auditExportTimeValid;
  if (auditEventType.trim()) auditExportParams.set("event_type", auditEventType.trim());
  if (exportActor) auditExportParams.set("actor_id", exportActor);
  if (exportTarget) auditExportParams.set("target_id", exportTarget);
  if (auditExportValid && exportFrom) auditExportParams.set("from", exportFrom.toISOString());
  if (auditExportValid && exportTo) auditExportParams.set("to", exportTo.toISOString());
  const auditExportHref = selectedGuildId && auditExportValid
    ? `/api/v1/guilds/${encodeURIComponent(selectedGuildId)}/audit/export?${auditExportParams.toString()}`
    : "#";
  const moderationExportParams = new URLSearchParams();
  const moderationExportTarget = normalizeAuditSnowflake(moderationTargetFilter);
  const moderationExportValid = !moderationTargetFilter.trim() || moderationExportTarget !== null;
  if (moderationExportValid && moderationExportTarget) moderationExportParams.set("target_id", moderationExportTarget);
  if (moderationActionFilter) moderationExportParams.set("action", moderationActionFilter);
  if (moderationStatusFilter) moderationExportParams.set("status", moderationStatusFilter);
  const moderationExportHref = selectedGuildId && selectedOverview?.can_view_audit && moderationExportValid
    ? `/api/v1/guilds/${encodeURIComponent(selectedGuildId)}/moderation/cases/export?${moderationExportParams.toString()}`
    : "#";

  const normalizedGuildSearch = normalizeGuildSearch(guildSearch);
  const filteredGuilds = guilds.filter((guild) =>
    normalizeGuildSearch(guild.name).includes(normalizedGuildSearch) ||
    guild.id.includes(normalizedGuildSearch)
  );

  const filteredAutoModRules = automodRules.filter(rule =>
    (automodRuleFilter === "all" || rule.rule_type === automodRuleFilter) &&
    (automodRuleStatusFilter === "all" || rule.enabled === (automodRuleStatusFilter === "enabled")) &&
    normalizeGuildSearch(rule.value).includes(normalizeGuildSearch(automodRuleSearch))
  );

  return (
    <main className="shell">
      <a className="skip-link" href="#main-content">Skip to main content</a>
      <header className="topbar">
        <a className="brand" href="/" aria-label="Calypsa home">
          <span className="brand-mark">C</span>
          <span>CALYPSA</span>
        </a>
        <span className="topbar-label">SERVER MANAGEMENT</span>
      </header>

      <section className="hero" id="main-content" tabIndex={-1} aria-labelledby="page-title">
        <div className="eyebrow"><span className="status-dot" /> CONTROL CENTER</div>
        <h1 id="page-title">Your servers.<br /><span>Under control.</span></h1>
        <p className="intro">
          A unified workspace for moderation, security, automation and server operations.
        </p>

        <div className="panel">
          {loading ? (
            <p role="status" className="muted">Checking your session and servers…</p>
          ) : user ? (
            <>
              <div className="signed-in">
                <div>
                  <span className="panel-label">SIGNED IN AS</span>
                  <strong>{user.username}</strong>
                  <span className="user-id">Discord ID · {user.user_id}</span>
                </div>
                <button className="secondary-button" onClick={logout} disabled={busy}>
                  {busy ? "Signing out…" : "Sign out"}
                </button>
              </div>
              <section className="guild-section" aria-labelledby="guild-heading" aria-busy={guildsRefreshing}>
                <div className="guild-heading">
                  <div>
                    <span className="panel-label">SERVER ACCESS</span>
                    <h2 id="guild-heading">Servers you manage</h2>
                  </div>
                  <span className="guild-count">{guilds.length} AVAILABLE</span>
                </div>
                {guilds.length ? (
                  <>
                    <div className="guild-tools">
                      <label className="guild-search">
                        <span className="sr-only">Search managed servers</span>
                        <input
                          type="search"
                          aria-label="Search managed servers"
                          placeholder="Search by server name or ID…"
                          value={guildSearch}
                          onChange={(event) => setGuildSearch(event.target.value)}
                        />
                      </label>
                      <div className="guild-tools-actions">
                        <span className="guild-count" aria-live="polite">{filteredGuilds.length} MATCHING</span>
                        <button
                          type="button"
                          className="secondary-button refresh-servers"
                          onClick={() => void refreshGuilds()}
                          disabled={guildsRefreshing}
                        >
                          {guildsRefreshing ? "Refreshing…" : "Refresh servers"}
                        </button>
                      </div>
                    </div>
                    {filteredGuilds.length ? (
                      <div className="guild-grid">
                        {filteredGuilds.map((guild) => (
                      <button
                        className="guild-card"
                        key={guild.id}
                        aria-pressed={selectedGuildId === guild.id}
                        aria-busy={overviewLoading && selectedGuildId === guild.id}
                        onClick={() => void selectGuild(guild.id)}
                      >
                        <GuildAvatar guild={guild} key={guild.id} />
                        <span className="guild-copy">
                          <strong>{guild.name}</strong>
                          <small>{guild.is_owner ? "Owner" : "Manage Server"}</small>
                        </span>
                        <span className="guild-arrow" aria-hidden="true">↗</span>
                      </button>
                        ))}
                      </div>
                    ) : (
                      <p className="empty-state" role="status">
                        No managed servers match “{guildSearch.trim()}”. Clear the search to see all servers.
                      </p>
                    )}
                  </>
                ) : (
                  <p className="empty-state" role="status">No servers with Manage Server or Administrator access were found.</p>
                )}
                {overviewLoading && <p className="muted" role="status">Loading server details…</p>}
                {selectedOverview && (
                  <>
                  <section className="guild-overview" aria-label="Server overview" aria-busy={settingsBusy}>
                    <div>
                      <span className="panel-label">SELECTED SERVER</span>
                      <h3>{selectedOverview.guild.name}</h3>
                      <span className="user-id">Discord ID · {selectedOverview.guild.id}</span>
                      <button
                        type="button"
                        className="copy-guild-id"
                        aria-live="polite"
                        onClick={() => void copyGuildId()}
                      >
                        {copiedGuildId ? "Copied" : "Copy server ID"}
                      </button>
                    </div>
                    <div className="overview-status">
                      <span>Configuration</span>
                      <strong>{selectedOverview.configuration.configured ? "Initialized" : "Not initialized"}</strong>
                    </div>
                    <div className="overview-status">
                      <span>Server controls</span>
                      <strong>
                        {selectedOverview.configuration.enabled === null
                          ? "Awaiting setup"
                          : selectedOverview.configuration.enabled ? "Enabled" : "Disabled"}
                      </strong>
                    </div>
                    {selectedOverview.can_manage_settings && (
                      <>
                        {selectedOverview.configuration.enabled === null && (
                          <p className="owner-note">
                            Initialize this server to create its settings record and enable Calypsa.
                          </p>
                        )}
                        <button
                          className="secondary-button settings-toggle"
                          onClick={() => void toggleCalypsaAvailability()}
                          disabled={settingsBusy}
                        >
                          {settingsBusy
                            ? "Saving…"
                            : selectedOverview.configuration.enabled === null
                              ? "Initialize Calypsa"
                              : selectedOverview.configuration.enabled ? "Disable Calypsa" : "Enable Calypsa"}
                        </button>
                      </>
                    )}
                    {!selectedOverview.can_manage_settings && (
                      <p className="owner-note">Requires the security.manage permission in Calypsa.</p>
                    )}
                  </section>
                  <DashboardOperations
                    key={`dashboard-operations-${selectedOverview.guild.id}`}
                    guildId={selectedOverview.guild.id}
                    canManageBackups={selectedOverview.can_manage_backups === true}
                    canManageAutomation={selectedOverview.can_manage_automation === true}
                    canSchedule={selectedOverview.can_schedule_automation === true}
                    canRequestSchedule={selectedOverview.can_request_scheduled_jobs === true}
                    canApproveSchedules={selectedOverview.can_approve_scheduled_jobs === true}
                    canRequestMassban={selectedOverview.can_request_massban === true}
                    canReviewMassban={selectedOverview.can_review_massban === true}
                    canExecuteMassban={selectedOverview.can_execute_massban === true}
                    canBypassMassban={selectedOverview.can_bypass_massban === true}
                    canViewCaseNotes={selectedOverview.can_view_case_notes === true}
                    canAddCaseNotes={selectedOverview.can_add_case_notes === true}
                    canModerateWarn={selectedOverview.can_moderate_warn === true}
                    canModerateTimeout={selectedOverview.can_moderate_timeout === true}
                    canModerateKick={selectedOverview.can_moderate_kick === true}
                    canModerateBan={selectedOverview.can_moderate_ban === true}
                    canModerateSoftban={selectedOverview.can_moderate_softban === true}
                    canManageDiscordRoles={selectedOverview.can_manage_discord_roles === true}
                  />
                  <DashboardExtensions key={`dashboard-extensions-${selectedOverview.guild.id}`} guildId={selectedOverview.guild.id} />
                  {selectedOverview.can_manage_settings && (
                    <section className="security-settings-panel" aria-label="Security settings" aria-busy={securitySaving}>
                      <div className="guild-heading">
                        <div>
                          <span className="panel-label">PROTECTION</span>
                          <h2>Security settings</h2>
                        </div>
                        <span className="guild-count">SECURITY.MANAGE</span>
                      </div>
                      {securityDraft ? (
                        <div className="security-form">
                          <label className="security-switch">
                            <input
                              type="checkbox"
                              checked={securityDraft.raid_enabled}
                              onChange={(event) => updateSecurityDraft("raid_enabled", event.target.checked)}
                            />
                            <span>Enable raid protection</span>
                          </label>
                          <label className="security-field">
                            <span>Raid join threshold</span>
                            <input type="number" min="2" max="50" value={securityDraft.raid_join_threshold}
                              onChange={(event) => updateSecurityDraft("raid_join_threshold", Number(event.target.value))} />
                          </label>
                          <label className="security-field">
                            <span>Raid window (seconds)</span>
                            <input type="number" min="5" max="120" value={securityDraft.raid_window_seconds}
                              onChange={(event) => updateSecurityDraft("raid_window_seconds", Number(event.target.value))} />
                          </label>
                          <label className="security-switch">
                            <input
                              type="checkbox"
                              checked={securityDraft.anti_nuke_enabled}
                              onChange={(event) => updateSecurityDraft("anti_nuke_enabled", event.target.checked)}
                            />
                            <span>Enable anti-nuke protection</span>
                          </label>
                          <label className="security-field">
                            <span>Nuke action threshold</span>
                            <input type="number" min="2" max="20" value={securityDraft.nuke_action_threshold}
                              onChange={(event) => updateSecurityDraft("nuke_action_threshold", Number(event.target.value))} />
                          </label>
                          <label className="security-field">
                            <span>Nuke window (seconds)</span>
                            <input type="number" min="5" max="120" value={securityDraft.nuke_window_seconds}
                              onChange={(event) => updateSecurityDraft("nuke_window_seconds", Number(event.target.value))} />
                          </label>
                          <label className="security-field">
                            <span>Honeypot channel ID</span>
                            <input type="text" inputMode="numeric" value={securityDraft.honeypot_channel_id ?? ""}
                              onChange={(event) => updateSecurityDraft("honeypot_channel_id", event.target.value || null)} />
                          </label>
                          <label className="security-field">
                            <span>Alert channel ID</span>
                            <input type="text" inputMode="numeric" value={securityDraft.alert_channel_id ?? ""}
                              onChange={(event) => updateSecurityDraft("alert_channel_id", event.target.value || null)} />
                          </label>
                          <button className="secondary-button security-save" onClick={() => void saveSecuritySettings()} disabled={securitySaving}>
                            {securitySaving ? "Saving…" : "Save security settings"}
                          </button>
                        </div>
                      ) : (
                        <p className="empty-state">Security settings could not be loaded.</p>
                      )}
                      {securityError && <p className="error" role="alert">{securityError}</p>}
                    </section>
                  )}
                  {selectedOverview.can_manage_rbac && (
                    <section className="rbac-panel" aria-label="RBAC roles" aria-busy={rbacBusy}>
                      <div className="guild-heading">
                        <div>
                          <span className="panel-label">ACCESS CONTROL</span>
                          <h2>Managed roles</h2>
                        </div>
                        <span className="guild-count">RBAC.MANAGE</span>
                      </div>
                      <form className="role-create-form" onSubmit={(event) => void createDashboardRole(event)}>
                        <label>
                          <span>Role name</span>
                          <input aria-label="New role name" maxLength={50} value={newRoleName}
                            onChange={(event) => setNewRoleName(event.target.value)} />
                        </label>
                        <label>
                          <span>Priority</span>
                          <input aria-label="New role priority" type="number" min="0" max="1000"
                            value={newRolePriority} onChange={(event) => setNewRolePriority(Number(event.target.value))} />
                        </label>
                        <button className="secondary-button" type="submit" disabled={rbacBusy || !newRoleName.trim()}>
                          {rbacBusy ? "Saving…" : "Create role"}
                        </button>
                      </form>
                      {selectedOverview.roles?.length ? (
                        <div className="role-list">
                          {selectedOverview.roles.map((role) => (
                            <article className="role-card" key={role.id}>
                              <div className="role-card-heading">
                                <strong>{role.name}</strong>
                                <span>Priority {role.priority}{role.is_system ? " · System" : ""}</span>
                              </div>
                              <p>{role.member_count} assigned members</p>
                              <div className="role-permissions">
                                {role.permissions.map((permission) => (
                                  <span className="role-permission-item" key={permission}>
                                    <code>{permission}</code>
                                    <button
                                      aria-label={`Remove ${permission} from ${role.name}`}
                                      disabled={rbacBusy}
                                      onClick={() => void changeDashboardRolePermission(role, permission, false)}
                                    >×</button>
                                  </span>
                                ))}
                              </div>
                              <div className="role-members">
                                {role.members.map((memberId) => (
                                  <span className="role-member-item" key={memberId}>
                                    <code>{memberId}</code>
                                    <button
                                      aria-label={`Remove ${role.name} from member ${memberId}`}
                                      disabled={rbacBusy}
                                      onClick={() => void revokeDashboardRoleMember(role, memberId)}
                                    >×</button>
                                  </span>
                                ))}
                              </div>
                              <div className="role-actions">
                                <label>
                                  <span className="sr-only">Discord member ID to add to {role.name}</span>
                                  <input
                                    aria-label={`Discord member ID to add to ${role.name}`}
                                    inputMode="numeric"
                                    value={roleMemberDrafts[role.id] ?? ""}
                                    onChange={(event) => setRoleMemberDrafts((current) => ({
                                      ...current, [role.id]: event.target.value
                                    }))}
                                  />
                                </label>
                                <button
                                  className="secondary-button"
                                  aria-label={`Assign ${role.name} to member`}
                                  disabled={rbacBusy || !roleMemberDrafts[role.id]?.trim()}
                                  onClick={() => void assignDashboardRoleMember(role)}
                                >Assign member</button>
                                <label>
                                  <span className="sr-only">Permission to add to {role.name}</span>
                                  <select
                                    aria-label={`Permission to add to ${role.name}`}
                                    value={rolePermissionDrafts[role.id] ?? ""}
                                    onChange={(event) => setRolePermissionDrafts((current) => ({
                                      ...current, [role.id]: event.target.value
                                    }))}
                                  >
                                    <option value="">Select permission</option>
                                    {(selectedOverview.permission_catalog ?? []).filter((permission) => !role.permissions.includes(permission)).map((permission) => (
                                      <option key={permission} value={permission}>{permission}</option>
                                    ))}
                                  </select>
                                  <small className="muted role-permission-help">
                                    {(selectedOverview.permission_catalog ?? []).filter((permission) => !role.permissions.includes(permission)).length} available of {(selectedOverview.permission_catalog ?? []).length} registered permissions. Already granted keys are hidden. Full catalog: /permission-catalog or ;permission-catalog [page]. Discord autocomplete returns at most 25 matches, so search by namespace or permission text.
                                  </small>
                                </label>
                                <button
                                  className="secondary-button"
                                  disabled={rbacBusy || !rolePermissionDrafts[role.id]}
                                  onClick={() => {
                                    const permission = rolePermissionDrafts[role.id];
                                    if (permission) void changeDashboardRolePermission(role, permission, true);
                                  }}
                                  aria-label={`Add permission to ${role.name}`}
                >Add permission</button>
                                {!role.is_system && (
                                  <button className="danger-button" disabled={rbacBusy}
                                    onClick={() => void deleteDashboardRole(role)}
                                    aria-label={`Delete ${role.name} role`}>Delete role</button>
                                )}
                              </div>
                            </article>
                          ))}
                        </div>
                      ) : (
                        <p className="empty-state" role="status">No managed roles have been configured for this server.</p>
                      )}
                      {rbacError && <p className="error" role="alert">{rbacError}</p>}
                    </section>
                  )}
                  {selectedOverview.can_manage_automod && (
                    <section className="automod-panel" aria-label="AutoMod settings" aria-busy={automodSaving}>
                      <div className="guild-heading">
                        <div>
                          <span className="panel-label">AUTOMATED MODERATION</span>
                          <h2>AutoMod settings</h2>
                        </div>
                        <span className="guild-count">AUTOMOD.MANAGE</span>
                      </div>
                      {automodDraft ? (
                        <div className="automod-form">
                          <label className="security-switch">
                            <input type="checkbox" checked={automodDraft.enabled}
                              onChange={(event) => updateAutoModDraft("enabled", event.target.checked)} />
                            <span>Enable AutoMod</span>
                          </label>
                          <label className="security-field">
                            <span>Spam threshold</span>
                            <input type="number" min="2" max="20" value={automodDraft.spam_threshold}
                              onChange={(event) => updateAutoModDraft("spam_threshold", Number(event.target.value))} />
                          </label>
                          <label className="security-field">
                            <span>Spam window (seconds)</span>
                            <input type="number" min="1" max="60" value={automodDraft.spam_window_seconds}
                              onChange={(event) => updateAutoModDraft("spam_window_seconds", Number(event.target.value))} />
                          </label>
                          <label className="security-field">
                            <span>Mention limit</span>
                            <input type="number" min="1" max="50" value={automodDraft.mention_limit}
                              onChange={(event) => updateAutoModDraft("mention_limit", Number(event.target.value))} />
                          </label>
                          <label className="security-field">
                            <span>Emoji limit</span>
                            <input type="number" min="1" max="50" value={automodDraft.emoji_limit}
                              onChange={(event) => updateAutoModDraft("emoji_limit", Number(event.target.value))} />
                          </label>
                          <label className="security-field">
                            <span>Maximum attachments</span>
                            <input type="number" min="0" max="20" value={automodDraft.max_attachments}
                              onChange={(event) => updateAutoModDraft("max_attachments", Number(event.target.value))} />
                          </label>
                          <label className="security-switch">
                            <input type="checkbox" checked={automodDraft.block_links}
                              onChange={(event) => updateAutoModDraft("block_links", event.target.checked)} />
                            <span>Block links</span>
                          </label>
                          <label className="security-switch">
                            <input type="checkbox" checked={automodDraft.block_invites}
                              onChange={(event) => updateAutoModDraft("block_invites", event.target.checked)} />
                            <span>Block Discord invites</span>
                          </label>
                          <button className="secondary-button security-save" onClick={() => void saveAutoModSettings()} disabled={automodSaving}>
                            {automodSaving ? "Saving…" : "Save AutoMod settings"}
                          </button>
                        </div>
                      ) : (
                        <p className="empty-state">AutoMod settings could not be loaded.</p>
                      )}
                      {automodError && <p className="error" role="alert">{automodError}</p>}

                      <div className="automod-rules">
                        <div className="automod-rules-heading"><div><h3>Blocked words and domains</h3><p>Messages containing these values can be flagged by AutoMod.</p></div>
                          <span className="guild-count">{automodRules.length} RULE{automodRules.length === 1 ? "" : "S"}</span></div>
                        <form className="automod-rule-form" aria-label="Add AutoMod rule" onSubmit={(event) => void createAutoModRule(event)}>
                          <label><span>Rule type</span><select value={automodRuleType} disabled={automodRulesBusy}
                            onChange={event => setAutomodRuleType(event.target.value as DashboardAutoModRule["rule_type"])}>
                            <option value="keyword">Blocked keyword</option><option value="domain">Blocked domain</option></select></label>
                          <label><span>{automodRuleType === "keyword" ? "Keyword" : "Domain"}</span>
                            <input value={automodRuleValue} maxLength={automodRuleType === "keyword" ? 100 : 253} disabled={automodRulesBusy} required
                              placeholder={automodRuleType === "keyword" ? "e.g. spam phrase" : "e.g. example.com"}
                              onChange={event => setAutomodRuleValue(event.target.value)} /></label>
                          <button type="submit" className="secondary-button" disabled={automodRulesBusy || !automodRuleValue.trim()}>{automodRulesBusy ? "Working…" : "Add rule"}</button>
                        </form>
                        <div className="automod-rule-filters" aria-label="AutoMod rule filters">
                          <label><span>Search rules</span><input type="search" aria-label="Search AutoMod rules" value={automodRuleSearch}
                            onChange={event => setAutomodRuleSearch(event.target.value)} placeholder="Search keywords or domains" /></label>
                          <label><span>Rule type</span><select aria-label="Filter AutoMod rules by type" value={automodRuleFilter}
                            onChange={event => setAutomodRuleFilter(event.target.value as "all" | DashboardAutoModRule["rule_type"])}>
                            <option value="all">All types</option><option value="keyword">Keywords</option><option value="domain">Domains</option>
                          </select></label>
                          <label><span>Status</span><select aria-label="Filter AutoMod rules by status" value={automodRuleStatusFilter}
                            onChange={event => setAutomodRuleStatusFilter(event.target.value as "all" | "enabled" | "disabled")}>
                            <option value="all">All statuses</option><option value="enabled">Enabled only</option><option value="disabled">Disabled only</option>
                          </select></label>
                        </div>
                        {filteredAutoModRules.length ? <ul className="automod-rule-list" aria-label="Configured AutoMod rules">
                          {filteredAutoModRules.map(rule => <li key={rule.id}><span className="automod-rule-kind">{rule.rule_type === "keyword" ? "KEYWORD" : "DOMAIN"}</span>
                            <code>{rule.value}</code>
                            <button type="button" className="rule-toggle-button" disabled={automodRulesBusy}
                              aria-pressed={rule.enabled} aria-label={(rule.enabled ? "Disable" : "Enable") + " AutoMod rule " + rule.value}
                              onClick={() => void setAutoModRuleEnabled(rule, !rule.enabled)}>{rule.enabled ? "Enabled" : "Disabled"}</button>
                            <button type="button" className="danger-button" disabled={automodRulesBusy}
                              aria-label={"Delete AutoMod rule " + rule.value} onClick={() => void deleteAutoModRule(rule)}>Delete</button></li>)}
                        </ul> : <p className="empty-state" role="status">{automodRules.length ? "No AutoMod rules match the current filters." : "No blocked keywords or domains have been configured."}</p>}
                        {automodRulesError && <p className="error" role="alert">{automodRulesError}</p>}
                      </div>

                    </section>
                  )}
                  <section className="audit-panel" aria-label="Moderation case history" aria-busy={moderationLoading}>
                    <div className="guild-heading"><div><span className="panel-label">MODERATION</span><h2>Moderation case history</h2></div><span className="guild-count">{selectedOverview.can_view_audit ? "RBAC PROTECTED" : "RESTRICTED"}</span></div>
                    {selectedOverview.can_view_audit ? <>
                      <form className="audit-filters" aria-label="Moderation case filters" aria-describedby={moderationError.startsWith("Target ID") ? "moderation-filter-error" : undefined} aria-controls="moderation-case-list" onSubmit={event => { event.preventDefault(); void loadModerationCases(false); }}>
                        <label><span>Action</span><select aria-label="Filter moderation cases by action" value={moderationActionFilter} onChange={event => setModerationActionFilter(event.target.value)}><option value="">All actions</option>{["warn","timeout","mute","unmute","kick","ban","softban"].map(value => <option key={value} value={value}>{value}</option>)}</select></label>
                        <label><span>Status</span><select aria-label="Filter moderation cases by status" value={moderationStatusFilter} onChange={event => setModerationStatusFilter(event.target.value)}><option value="">All statuses</option>{["pending","completed","failed","partial"].map(value => <option key={value} value={value}>{value}</option>)}</select></label>
                        <label><span>Target ID</span><input id="moderation-target-id" aria-label="Filter moderation cases by target ID" inputMode="numeric" disabled={moderationLoading} aria-invalid={moderationError.startsWith("Target ID")} aria-describedby={moderationError.startsWith("Target ID") ? "moderation-filter-error" : undefined} value={moderationTargetFilter} onChange={event => setModerationTargetFilter(event.target.value)} /></label>
                        <button type="submit" className="secondary-button" disabled={moderationLoading}>{moderationLoading ? "Loading…" : "Apply case filters"}</button><button type="button" className="secondary-button" disabled={moderationLoading} onClick={() => void clearModerationFilters()}>Clear case filters</button><a className="secondary-button" href={moderationExportHref} aria-disabled={!moderationExportValid || moderationLoading} tabIndex={moderationExportValid && !moderationLoading ? 0 : -1} onClick={event => { if (!moderationExportValid || moderationLoading) event.preventDefault(); }}>Export cases CSV</a>
                      </form>
                      <ul id="moderation-case-list" className="audit-list" aria-label="Moderation cases" aria-busy={moderationLoading}>{moderationCases.map(item => <li key={item.id}><div><strong>#{item.case_number} · {item.action.toUpperCase()} · {item.status}</strong><span>Target {item.target_user_id} · Moderator {item.moderator_user_id}</span><span>Duration: {formatModerationDuration(item.duration_seconds)} · Expires: {formatModerationExpiry(item.expires_at)}</span><p>{item.reason}</p><button type="button" className="copy-audit-details" aria-live="polite" aria-label={`Copy moderation case ${item.case_number} details`} onClick={() => void copyModerationCaseDetails(item)}>{copiedModerationCaseId === item.id ? "Copied" : "Copy case JSON"}</button></div><time dateTime={getAuditTimestamp(item.created_at).dateTime}>{getAuditTimestamp(item.created_at).label}</time></li>)}</ul>
                      {moderationError && <p id="moderation-filter-error" className="error" role="alert">{moderationError}</p>}
                      {!moderationCases.length && <p className="empty-state" role="status">{moderationHasLoaded ? "No moderation cases match the selected filters." : "Load moderation cases to view this server’s history."}</p>}
                      <button className="secondary-button" disabled={moderationLoading} onClick={() => void loadModerationCases(false)}>Load / refresh cases</button>
                      {moderationCursor !== null && <button className="secondary-button" disabled={moderationLoading} onClick={() => void loadModerationCases(true)}>Load more cases</button>}
                    </> : <p className="owner-note">Moderation case history requires the logs.view permission in Calypsa.</p>}
                  </section>
                  <section className="audit-panel" aria-label="Audit history" aria-busy={auditLoading}>
                    <div className="guild-heading">
                      <div>
                        <span className="panel-label">ACTIVITY</span>
                        <h2>Recent audit events</h2>
                      </div>
                      <span className="guild-count">{selectedOverview.can_view_audit ? "RBAC PROTECTED" : "RESTRICTED"}</span>
                    </div>
                    {!selectedOverview.can_view_audit ? (
                      <p className="owner-note">Audit history requires the logs.view permission in Calypsa.</p>
                    ) : (
                      <>
                        <form className="audit-filters" aria-label="Audit history filters" aria-describedby={auditError ? "audit-filter-error" : undefined} aria-controls="audit-event-list" onSubmit={(event) => {
                          event.preventDefault();
                          void applyAuditFilters();
                        }}>
                          <label>
                            <span>Event type</span>
                            <input aria-label="Filter by event type" disabled={auditLoading} type="search" value={auditEventType}
                              onChange={(event) => { setAuditEventType(event.target.value); clearAuditErrorFor("other"); }} />
                          </label>
                          <label>
                            <span>Actor ID</span>
                            <input id="audit-actor-id" aria-label="Filter by actor ID" disabled={auditLoading} aria-invalid={auditError.startsWith("Actor ID")} aria-describedby={auditError.startsWith("Actor ID") ? "audit-filter-error" : undefined} inputMode="numeric" value={auditActorId}
                              onChange={(event) => { setAuditActorId(event.target.value); clearAuditErrorFor("actor"); }} />
                          </label>
                          <label>
                            <span>Target ID</span>
                            <input id="audit-target-id" aria-label="Filter by target ID" disabled={auditLoading} aria-invalid={auditError.startsWith("Target ID")} aria-describedby={auditError.startsWith("Target ID") ? "audit-filter-error" : undefined} inputMode="numeric" value={auditTargetId}
                              onChange={(event) => { setAuditTargetId(event.target.value); clearAuditErrorFor("target"); }} />
                          </label>
                          <label>
                            <span>From</span>
                            <input id="audit-from-date" aria-label="Filter from date" disabled={auditLoading} aria-invalid={auditError.startsWith("The audit date range")} aria-describedby={auditError.startsWith("The audit date range") ? "audit-filter-error" : undefined} type="datetime-local" value={auditFrom}
                              onChange={(event) => { setAuditFrom(event.target.value); clearAuditErrorFor("date"); }} />
                          </label>
                          <label>
                            <span>To</span>
                            <input id="audit-to-date" aria-label="Filter to date" disabled={auditLoading} aria-invalid={auditError.startsWith("The audit date range")} aria-describedby={auditError.startsWith("The audit date range") ? "audit-filter-error" : undefined} type="datetime-local" value={auditTo}
                              onChange={(event) => { setAuditTo(event.target.value); clearAuditErrorFor("date"); }} />
                          </label>
                          <button type="submit" className="secondary-button" aria-disabled={auditLoading}>Apply filters</button>
                          <button type="button" className="secondary-button" aria-disabled={auditLoading}
                            onClick={() => void clearAuditFilters()}>Clear filters</button>
                          <button type="button" className="secondary-button" aria-disabled={auditLoading}
                            onClick={() => void applyAuditFilters()}>Refresh audit history</button>
                          <a className="secondary-button" href={auditExportHref} aria-disabled={!auditExportValid} tabIndex={auditExportValid ? 0 : -1}
                            onClick={(event) => { if (!auditExportValid) event.preventDefault(); }}>Export CSV</a>
                        </form>
                        {auditLoading && (
                          <p className="muted" role="status">Loading audit history…</p>
                        )}
                        {auditError && (
                          <p id="audit-filter-error" className="error" role="alert">{auditError}</p>
                        )}
                        <ul id="audit-event-list" className="audit-list" aria-label="Audit events" aria-live="polite" aria-relevant="additions text">
                        {auditEvents.map((event) => (
                          <li key={event.id}>
                            <div>
                              <strong>{event.event_type.replaceAll("_", " ")}</strong>
                              <span>Actor {event.actor_id ?? "System"} · Target {event.target_id ?? "—"}</span>
                            </div>
                            <time dateTime={getAuditTimestamp(event.created_at).dateTime}>{getAuditTimestamp(event.created_at).label}</time>
                            {Object.keys(event.details ?? {}).length > 0 && (
                              <details className="audit-details">
                                <summary aria-label={`View redacted details for ${event.event_type.replaceAll("_", " ")} event`}>View redacted details</summary>
                                <button type="button" className="copy-audit-details" aria-live="polite" aria-label={`Copy redacted details for audit event ${event.id}`}
                                  onClick={() => void copyAuditEventDetails(event)}>
                                  {copiedAuditEventId === event.id ? "Copied" : "Copy JSON"}
                                </button>
                                <pre>{JSON.stringify(event.details, null, 2)}</pre>
                              </details>
                            )}
                          </li>
                        ))}
                      </ul>
                        {!auditLoading && !auditError && auditEvents.length === 0 && (
                          <p className="empty-state" role="status">No audit events are available for this server.</p>
                        )}
                      </>
                    )}
                    {auditCursor !== null && (
                      <button
                        className="secondary-button load-more-button"
                        aria-label={auditLoading ? "Loading more audit events" : "Load more audit events"}
                        aria-busy={auditLoading}
                        aria-describedby={auditError ? "audit-filter-error" : undefined}
                        aria-controls="audit-event-list"
                        onClick={() => void loadMoreAuditEvents()}
                        disabled={auditLoading}
                      >
                        {auditLoading ? "Loading…" : "Load more"}
                      </button>
                    )}
                  </section>
                  </>
                )}
              </section>
            </>
          ) : (
            <div className="sign-in">
              <div>
                <span className="panel-label">GET STARTED</span>
                <strong>Connect your Discord account</strong>
                <span className="muted">Authentication is handled securely by Discord.</span>
                {authNotice && <p className="error" role="alert">{authNotice}</p>}
              </div>
              <a className="primary-button" href="/auth/discord/login">
                Continue with Discord <span aria-hidden="true">↗</span>
              </a>
            </div>
          )}
          {error && <p className="error" role="alert">{error}</p>}
        </div>
      </section>

      <footer>
        <span>CALYPSA · DASHBOARD</span>
        <span>Secure server operations</span>
      </footer>
    </main>
  );
}
