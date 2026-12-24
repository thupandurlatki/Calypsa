import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import DashboardOperations from "./DashboardOperations";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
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
  canApproveSchedules: false
};

describe("DashboardOperations", () => {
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
});
