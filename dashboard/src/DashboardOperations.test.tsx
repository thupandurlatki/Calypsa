import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import DashboardOperations from "./DashboardOperations";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const jsonResponse = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { "Content-Type": "application/json" }
  });

const backup = {
  backup_id: "f3b30c08-2f29-4fe2-a4a7-3b4c4a2ab111",
  schema_version: 1,
  created_at: "2026-12-24T10:00:00Z",
  created_by: "123",
  integrity_valid: true,
  verification: "Backup integrity verified."
};

const jobResponse = {
  jobs: [{
    id: 42, job_type: "send_message", status: "queued",
    run_at: "2026-12-25T10:00:00Z", created_at: "2026-12-24T10:00:00Z",
    created_by: "123", reviewed_by: null, review_note: null,
    attempts: 0, max_attempts: 5, last_error: null,
    channel_id: "999", content_preview: "Scheduled announcement",
    delivered_message_id: null, delivery_resolution: null
  }],
  health: { total: 1, status_counts: { queued: 1 }, due_queued: 0, expired_running: 0, delivery_unknown: 0 },
  can_manage: true,
  can_approve: false,
  can_schedule: true,
  can_request_schedule: false
};

const defaultProps = {
  guildId: "123456",
  canManageBackups: true,
  canManageAutomation: true,
  canSchedule: true,
  canRequestSchedule: false,
  canApproveSchedules: false,
  canRequestMassban: false,
  canReviewMassban: false,
  canExecuteMassban: false,
  canBypassMassban: false,
  canViewCaseNotes: false,
  canAddCaseNotes: false,
  canModerateWarn: false,
  canModerateTimeout: false,
  canModerateKick: false,
  canModerateBan: false,
  canModerateSoftban: false,
  canManageDiscordRoles: false
};

describe("DashboardOperations", () => {
  it("queues a confirmed safe default Discord role creation", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (String(input).endsWith("/discord-roles")) {
        return jsonResponse({ job_id: 89, status: "queued", name: "Community Helper", queued: true }, 202);
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardOperations
      {...defaultProps}
      canManageBackups={false}
      canManageAutomation={false}
      canSchedule={false}
      canManageDiscordRoles={true}
    />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    expect(await screen.findByRole("region", { name: "Discord role creation" })).toBeInTheDocument();
    expect(screen.getByText(/Permission bitfields, role position, hoist and mentionability are not editable/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Discord role name"), {
      target: { value: "Community Helper" }
    });
    fireEvent.change(screen.getByLabelText("Discord role colour"), {
      target: { value: "#5865F2" }
    });
    fireEvent.change(screen.getByLabelText("Type CREATE DISCORD ROLE to confirm"), {
      target: { value: "CREATE DISCORD ROLE" }
    });
    fireEvent.click(screen.getByRole("button", { name: "Queue Discord role creation" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/123456/discord-roles",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          name: "Community Helper",
          color_hex: "#5865f2",
          confirmation: "CREATE DISCORD ROLE"
        })
      })
    ));
    expect(await screen.findByText(/queued as job #89/)).toBeInTheDocument();
  });

  it("queues one confirmed moderation action through the durable bot worker", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/moderation/actions")) {
        return jsonResponse({
          job_id: 88, status: "queued", action: "warn",
          target_user_id: "123456789012345678", queued: true
        }, 202);
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardOperations
      {...defaultProps}
      canManageBackups={false}
      canManageAutomation={false}
      canSchedule={false}
      canModerateWarn={true}
    />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    expect(await screen.findByRole("region", { name: "Live member moderation" })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Target Discord member ID"), {
      target: { value: "123456789012345678" }
    });
    fireEvent.change(screen.getByLabelText("Action"), { target: { value: "warn" } });
    fireEvent.change(screen.getByLabelText("Public moderation reason (1–1,000 characters)"), {
      target: { value: "Repeated spam" }
    });
    fireEvent.change(screen.getByLabelText("Type EXECUTE MODERATION to queue this action"), {
      target: { value: "EXECUTE MODERATION" }
    });
    fireEvent.click(screen.getByRole("button", { name: "Queue moderation action" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/123456/moderation/actions",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          target_user_id: "123456789012345678",
          action: "warn",
          reason: "Repeated spam",
          confirmation: "EXECUTE MODERATION",
          duration_seconds: null
        })
      })
    ));
    expect(await screen.findByText(/queued as job #88/)).toBeInTheDocument();
  });

  it("defaults the moderation form to the first action the operator can use", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => jsonResponse({})));
    render(<DashboardOperations
      {...defaultProps}
      canManageBackups={false}
      canManageAutomation={false}
      canSchedule={false}
      canModerateWarn={false}
      canModerateTimeout={true}
    />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    expect(await screen.findByLabelText("Action")).toHaveValue("timeout");
    expect(screen.getByLabelText("Timeout duration in seconds (1–2,419,200)")).toHaveValue(3600);
  });

  it("clears the previous server's operations and reloads after a guild switch", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/backups")) {
        return jsonResponse({ backups: url.includes("/123456/") ? [backup] : [] });
      }
      if (url.endsWith("/scheduled-jobs")) return jsonResponse({ ...jobResponse, jobs: [] });
      return jsonResponse({ requests: [] });
    });
    vi.stubGlobal("fetch", fetchMock);

    const view = render(<DashboardOperations {...defaultProps} />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    expect(await screen.findByText(/Backup f3b30c08/)).toBeTruthy();

    view.rerender(<DashboardOperations {...defaultProps} guildId="654321" />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/654321/backups",
      expect.objectContaining({ credentials: "same-origin" })
    ));
    expect(await screen.findByText("No configuration backups exist for this server yet.")).toBeTruthy();
    expect(screen.queryByText(/Backup f3b30c08/)).toBeNull();
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/654321/scheduled-jobs",
      expect.objectContaining({ credentials: "same-origin" })
    );
  });

  it("ignores a late operations response from the previous guild", async () => {
    let resolveOldBackup!: (response: Response) => void;
    const oldBackup = new Promise<Response>(resolve => { resolveOldBackup = resolve; });
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/v1/guilds/123456/backups") return oldBackup;
      if (url.endsWith("/backups")) return Promise.resolve(jsonResponse({ backups: [] }));
      if (url.endsWith("/scheduled-jobs")) return Promise.resolve(jsonResponse({ ...jobResponse, jobs: [] }));
      return Promise.resolve(jsonResponse({ requests: [] }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const view = render(<DashboardOperations {...defaultProps} />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/123456/backups",
      expect.objectContaining({ credentials: "same-origin" })
    ));

    view.rerender(<DashboardOperations {...defaultProps} guildId="654321" />);
    expect(await screen.findByText("No configuration backups exist for this server yet.")).toBeTruthy();
    resolveOldBackup(jsonResponse({ backups: [backup] }));
    await waitFor(() => expect(screen.queryByText(/Backup f3b30c08/)).toBeNull());
  });

  it("ignores a late backup action response after switching guilds and clears the old busy state", async () => {
    let resolveCreate!: (response: Response) => void;
    const createResponse = new Promise<Response>(resolve => { resolveCreate = resolve; });
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/v1/guilds/123456/backups" && init?.method === "POST") return createResponse;
      if (url.endsWith("/backups")) return Promise.resolve(jsonResponse({ backups: [] }));
      if (url.endsWith("/scheduled-jobs")) return Promise.resolve(jsonResponse({ ...jobResponse, jobs: [] }));
      return Promise.resolve(jsonResponse({ requests: [] }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const view = render(<DashboardOperations {...defaultProps} />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    await screen.findByText("No configuration backups exist for this server yet.");

    const createButton = screen.getByRole("button", { name: "Create backup" }) as HTMLButtonElement;
    fireEvent.click(createButton);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/123456/backups",
      expect.objectContaining({ method: "POST" })
    ));
    expect(createButton.disabled).toBe(true);

    view.rerender(<DashboardOperations {...defaultProps} guildId="654321" />);
    await screen.findByText("No configuration backups exist for this server yet.");
    expect((screen.getByRole("button", { name: "Create backup" }) as HTMLButtonElement).disabled).toBe(false);

    resolveCreate(jsonResponse({ backup }));
    await waitFor(() => expect(
      screen.queryByText("A new configuration backup was created and integrity-checked.")
    ).toBeNull());
    expect((screen.getByRole("button", { name: "Create backup" }) as HTMLButtonElement).disabled).toBe(false);
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/654321/backups",
      expect.objectContaining({ credentials: "same-origin" })
    );
  });

  it("does not surface a stale backup action error in the newly selected guild", async () => {
    let rejectPreview!: (reason: Error) => void;
    const previewResponse = new Promise<Response>((_resolve, reject) => { rejectPreview = reject; });
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/preview") && init?.method === "POST") return previewResponse;
      if (url.endsWith("/backups")) return Promise.resolve(jsonResponse({ backups: url.includes("/123456/") ? [backup] : [] }));
      if (url.endsWith("/scheduled-jobs")) return Promise.resolve(jsonResponse({ ...jobResponse, jobs: [] }));
      return Promise.resolve(jsonResponse({ requests: [] }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const view = render(<DashboardOperations {...defaultProps} />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    fireEvent.click(await screen.findByRole("button", { name: "Preview" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      `/api/v1/guilds/123456/backups/${backup.backup_id}/preview`,
      expect.objectContaining({ method: "POST" })
    ));

    view.rerender(<DashboardOperations {...defaultProps} guildId="654321" />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/654321/backups",
      expect.objectContaining({ credentials: "same-origin" })
    ));
    rejectPreview(new Error("Previous guild preview failed."));
    await waitFor(() => expect(screen.queryByText("Previous guild preview failed.")).toBeNull());
    expect(screen.queryByText(/Backup f3b30c08/)).toBeNull();
    expect((screen.getByRole("button", { name: "Create backup" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("rejects an old action after switching away and back to the same guild", async () => {
    let rejectOldPreview!: (reason: Error) => void;
    const oldPreview = new Promise<Response>((_resolve, reject) => { rejectOldPreview = reject; });
    let previewCalls = 0;
    const preview = {
      backup_id: backup.backup_id,
      mode: "additive_only",
      tables: { guild_settings: { would_add: 1, unchanged: 0, conflict: 0 } },
      totals: { would_add: 1, unchanged: 0, conflict: 0 }
    };
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/preview")) {
        previewCalls += 1;
        return previewCalls === 1 ? oldPreview : Promise.resolve(jsonResponse(preview));
      }
      if (url.endsWith("/backups")) {
        return Promise.resolve(jsonResponse({ backups: url.includes("/123456/") ? [backup] : [] }));
      }
      if (url.endsWith("/scheduled-jobs")) return Promise.resolve(jsonResponse({ ...jobResponse, jobs: [] }));
      return Promise.resolve(jsonResponse({ requests: [] }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const view = render(<DashboardOperations {...defaultProps} />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    fireEvent.click(await screen.findByRole("button", { name: "Preview" }));
    await waitFor(() => expect(previewCalls).toBe(1));

    view.rerender(<DashboardOperations {...defaultProps} guildId="654321" />);
    await screen.findByText("No configuration backups exist for this server yet.");
    view.rerender(<DashboardOperations {...defaultProps} />);
    fireEvent.click(await screen.findByRole("button", { name: "Preview" }));

    expect(await screen.findByText("Restore preview · Additive only")).toBeTruthy();
    rejectOldPreview(new Error("Stale first-visit preview failed."));
    await waitFor(() => expect(screen.queryByText("Stale first-visit preview failed.")).toBeNull());
    expect(screen.getByText("Restore preview · Additive only")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Prepare restore confirmation" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("loads backups and scheduled jobs only after the operator opens the panel", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ backups: [backup] }))
      .mockResolvedValueOnce(jsonResponse(jobResponse));
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardOperations {...defaultProps} />);
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    expect(await screen.findByText(/Backup f3b30c08/)).toBeTruthy();
    expect(screen.getByText(/#42 · send message · queued/)).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("schedules a message through the guild-scoped API", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(jobResponse))
      .mockResolvedValueOnce(jsonResponse({ job: jobResponse.jobs[0], requires_approval: false }, 201))
      .mockResolvedValueOnce(jsonResponse(jobResponse));
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardOperations {...defaultProps} canManageBackups={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    await screen.findByText(/#42 · send message · queued/);

    fireEvent.change(screen.getByLabelText("Discord channel ID"), { target: { value: "999" } });
    fireEvent.change(screen.getByLabelText("Send at"), { target: { value: "2026-12-25T10:00" } });
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Scheduled announcement" } });
    fireEvent.click(screen.getByRole("button", { name: "Schedule message" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/123456/scheduled-jobs",
      expect.objectContaining({
        method: "POST",
        body: expect.stringContaining('"content":"Scheduled announcement"')
      })
    ));
  });

  it("requires the explicit phrase before applying an additive backup restore", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ backups: [backup] }))
      .mockResolvedValueOnce(jsonResponse({
        backup_id: backup.backup_id,
        mode: "additive_only",
        tables: { guild_settings: { would_add: 1, unchanged: 0, conflict: 0 } },
        totals: { would_add: 1, unchanged: 0, conflict: 0 }
      }))
      .mockResolvedValueOnce(jsonResponse({
        request_id: "6b54b116-08c3-4d95-953d-4b6d39dfc148",
        token: "one-time-secret-token",
        backup_id: backup.backup_id,
        expires_at: "2026-12-24T10:05:00Z",
        confirmation_phrase: "RESTORE ADDITIVE CONFIGURATION"
      }))
      .mockResolvedValueOnce(jsonResponse({ added: 1, unchanged: 0, conflicts: 0 }))
      .mockResolvedValueOnce(jsonResponse({ backups: [backup] }));
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardOperations {...defaultProps} canManageAutomation={false} canSchedule={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    fireEvent.click(await screen.findByRole("button", { name: "Preview" }));
    fireEvent.click(await screen.findByRole("button", { name: "Prepare restore confirmation" }));

    const apply = await screen.findByRole("button", { name: "Apply additive restore" });
    expect((apply as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Type RESTORE ADDITIVE CONFIGURATION"), {
      target: { value: "RESTORE ADDITIVE CONFIGURATION" }
    });
    expect((apply as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(apply);

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/123456/backups/restore",
      expect.objectContaining({ method: "POST", body: expect.stringContaining("one-time-secret-token") })
    ));
  });
  it("submits a massban request for independent review after the exact confirmation phrase", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ requests: [] }))
      .mockResolvedValueOnce(jsonResponse({
        request_id: 77,
        message: "Request submitted. No bans have been executed."
      }, 201))
      .mockResolvedValueOnce(jsonResponse({ requests: [] }));
    vi.stubGlobal("fetch", fetchMock);

    render(
      <DashboardOperations
        {...defaultProps}
        canManageBackups={false}
        canManageAutomation={false}
        canSchedule={false}
        canRequestMassban
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    await screen.findByText("No massban requests are available to this account.");

    fireEvent.change(screen.getByLabelText("Member IDs (comma-separated, 1–5)"), {
      target: { value: "123456789012345678, 234567890123456789" }
    });
    fireEvent.change(screen.getByLabelText("Reason"), {
      target: { value: "Coordinated raid accounts" }
    });
    const submit = screen.getByRole("button", { name: "Submit for independent approval" });
    expect((submit as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Type REQUEST MASSBAN to submit"), {
      target: { value: "REQUEST MASSBAN" }
    });
    expect((submit as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(submit);

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/123456/massban-requests",
      expect.objectContaining({
        method: "POST",
        body: expect.stringContaining('"confirmation":"REQUEST MASSBAN"')
      })
    ));
  });

  it("does not expose approval controls to the original massban requester", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(jsonResponse({
      requests: [{
        id: 88, requester_id: "123", target_user_ids: ["900"],
        target_count: 1, reason: "Raid", status: "pending_approval",
        created_at: null, expires_at: null, reviewer_id: null, reviewed_at: null,
        review_note: null, results: [], can_review: false
      }]
    }));
    vi.stubGlobal("fetch", fetchMock);

    render(
      <DashboardOperations
        {...defaultProps}
        canManageBackups={false}
        canManageAutomation={false}
        canSchedule={false}
        canRequestMassban
        canReviewMassban
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    expect(await screen.findByText("Request #88 · pending approval")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve & execute" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
  });

  it("loads private case notes using the selected case number", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(jsonResponse({
      case_number: 42,
      notes: [{
        id: 7, author_user_id: "456",
        note: "Verified the member's appeal details.",
        created_at: "2026-12-24T11:00:00Z"
      }]
    }));
    vi.stubGlobal("fetch", fetchMock);

    render(
      <DashboardOperations
        {...defaultProps}
        canManageBackups={false}
        canManageAutomation={false}
        canSchedule={false}
        canViewCaseNotes
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    fireEvent.change(screen.getByLabelText("Case number"), { target: { value: "42" } });
    fireEvent.click(screen.getByRole("button", { name: "Load notes" }));

    expect(await screen.findByText("Verified the member's appeal details.")).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/123456/moderation/cases/42/notes",
      expect.objectContaining({ credentials: "same-origin" })
    );
  });

  it("adds a private case note through the RBAC-protected endpoint", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(jsonResponse({
      id: 8,
      case_number: 42,
      author_user_id: "123",
      note: "Reviewed appeal.",
      created_at: "2026-12-24T11:00:00Z"
    }, 201));
    vi.stubGlobal("fetch", fetchMock);

    render(
      <DashboardOperations
        {...defaultProps}
        canManageBackups={false}
        canManageAutomation={false}
        canSchedule={false}
        canAddCaseNotes
      />
    );
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    fireEvent.change(screen.getByLabelText("Case number"), { target: { value: "42" } });
    fireEvent.change(screen.getByLabelText("New private note (1–1,000 characters)"), {
      target: { value: "Reviewed appeal." }
    });
    fireEvent.click(screen.getByRole("button", { name: "Add private note" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/123456/moderation/cases/42/notes",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ note: "Reviewed appeal." })
      })
    ));
  });


  it("uses action-specific confirmations when resolving an ambiguous channel action", async () => {
    const actionJobResponse = {
      ...jobResponse,
      jobs: [{
        ...jobResponse.jobs[0],
        job_type: "channel_action",
        status: "delivery_unknown",
        last_error: "Discord lock outcome is unknown."
      }],
      health: {
        ...jobResponse.health,
        status_counts: { delivery_unknown: 1 },
        delivery_unknown: 1
      }
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/scheduled-jobs/42/resolve")) {
        return jsonResponse({ job_id: 42, status: "resolved" });
      }
      if (url.endsWith("/scheduled-jobs")) return jsonResponse(actionJobResponse);
      if (url.endsWith("/backups")) return jsonResponse({ backups: [] });
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);

    render(<DashboardOperations {...defaultProps} canManageBackups={false} canSchedule={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    expect(await screen.findByText(/#42 · channel action · delivery unknown/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Mark applied" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/123456/scheduled-jobs/42/resolve",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          action: "applied",
          confirmation: "I_VERIFIED_ACTION_APPLIED"
        })
      })
    ));
    expect(confirmSpy).toHaveBeenCalledWith(
      "Confirm that you inspected the affected resource and verified the action was applied."
    );

    fireEvent.click(screen.getByRole("button", { name: "Retry (verified not applied)" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/123456/scheduled-jobs/42/resolve",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          action: "not_applied",
          confirmation: "I_VERIFIED_ACTION_NOT_APPLIED"
        })
      })
    ));
    expect(confirmSpy).toHaveBeenCalledWith(
      "Confirm that you inspected the affected resource and verified the action was not applied. This will queue the action again."
    );
  });


  it("loads a searchable live role catalog and submits the selected role ID", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [
        { id: "234567890123456789", name: "Community Helper", position: 4, color: 5793266 },
        { id: "345678901234567890", name: "Moderator", position: 8, color: 0 }
      ] });
      if (url.endsWith("/discord-roles/assignments")) return jsonResponse({
        job_id: 91, status: "queued", action: "assign",
        target_user_id: "123456789012345678",
        role_id: "234567890123456789", queued: true
      }, 202);
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardOperations
      {...defaultProps}
      canManageBackups={false}
      canManageAutomation={false}
      canSchedule={false}
      canManageDiscordRoles
    />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    expect(await screen.findByRole("region", { name: "Discord member role assignment" })).toBeInTheDocument();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/123456/roles/catalog", expect.anything()
    ));
    expect(await screen.findByRole("option", { name: /Community Helper/ })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Search Discord roles"), { target: { value: "moder" } });
    expect(screen.getByRole("option", { name: /Moderator/ })).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: /Community Helper/ })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search Discord roles"), { target: { value: "helper" } });
    fireEvent.change(screen.getByLabelText("Discord role"), { target: { value: "234567890123456789" } });
    fireEvent.change(screen.getByLabelText("Target Discord member ID"), {
      target: { value: "123456789012345678" }
    });
    fireEvent.change(screen.getByLabelText("Discord role change action"), { target: { value: "assign" } });
    fireEvent.change(screen.getByLabelText("Reason (1–1,000 characters)"), {
      target: { value: "Promoted to community helper" }
    });
    fireEvent.change(screen.getByLabelText("Type ASSIGN DISCORD ROLE to confirm"), {
      target: { value: "ASSIGN DISCORD ROLE" }
    });
    fireEvent.click(screen.getByRole("button", { name: "Queue Discord role change" }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/123456/discord-roles/assignments",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          target_user_id: "123456789012345678",
          role_id: "234567890123456789",
          action: "assign",
          reason: "Promoted to community helper",
          confirmation: "ASSIGN DISCORD ROLE"
        })
      })
    ));
    expect(await screen.findByText(/queued as job #91/)).toBeInTheDocument();
  });

  it("isolates an empty or failed role catalog from other Dashboard operations", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).endsWith("/roles/catalog")) {
        return new Response(JSON.stringify({ detail: "Discord role catalog is unavailable." }), {
          status: 503, headers: { "Content-Type": "application/json" }
        });
      }
      if (String(input).endsWith("/scheduled-jobs")) return jsonResponse({ jobs: [], health: null });
      return jsonResponse({ backups: [], requests: [] });
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardOperations
      {...defaultProps} canManageBackups={false} canManageAutomation={false}
      canSchedule={false} canManageDiscordRoles
    />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    expect(await screen.findByText("Discord role catalog is unavailable.")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Discord member role assignment" })).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Discord role" })).toBeDisabled();
  });

  it("shows an explicit empty state when the bot has no assignable Discord roles", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      return jsonResponse({ backups: [], requests: [], jobs: [], health: null });
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardOperations
      {...defaultProps} canManageBackups={false} canManageAutomation={false}
      canSchedule={false} canManageDiscordRoles
    />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    expect(await screen.findByText("No manageable roles are available to this bot.")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Discord role" })).toBeDisabled();
  });

  it("discards a stale role catalog response after switching guilds", async () => {
    let resolveOldCatalog!: (response: Response) => void;
    const oldCatalog = new Promise<Response>(resolve => { resolveOldCatalog = resolve; });
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/v1/guilds/123456/roles/catalog") return oldCatalog;
      if (url === "/api/v1/guilds/654321/roles/catalog") {
        return Promise.resolve(jsonResponse({ roles: [
          { id: "345678901234567890", name: "New Guild Role", position: 5, color: 0 }
        ] }));
      }
      return Promise.resolve(jsonResponse({ backups: [], requests: [], jobs: [], health: null }));
    });
    vi.stubGlobal("fetch", fetchMock);
    const props = {
      ...defaultProps, canManageBackups: false, canManageAutomation: false,
      canSchedule: false, canManageDiscordRoles: true
    };
    const view = render(<DashboardOperations {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/guilds/123456/roles/catalog", expect.anything()
    ));

    view.rerender(<DashboardOperations {...props} guildId="654321" />);
    expect(await screen.findByRole("option", { name: /New Guild Role/ })).toBeInTheDocument();
    resolveOldCatalog(jsonResponse({ roles: [
      { id: "234567890123456789", name: "Stale Old Guild Role", position: 7, color: 0 }
    ] }));
    await waitFor(() => expect(screen.queryByRole("option", { name: /Stale Old Guild Role/ })).not.toBeInTheDocument());
    expect(screen.getByRole("option", { name: /New Guild Role/ })).toBeInTheDocument();
  });


});
