import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import DashboardExtensions from "./DashboardExtensions";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const jsonResponse = (value: unknown): Response => new Response(JSON.stringify(value), {
  status: 200,
  headers: { "Content-Type": "application/json" },
});

const baseCapabilities = {
  community: false, community_suggest: false, community_report: false,
  community_poll: false, roles: false, security: false, audit_view: false,
  audit_manage: false, voice: false, warning_policy: false, mute_role: false,
  blacklist: false, allowlist: false, channel_lock: true, channel_unlock: true,
  channel_slowmode: true, channel_purge: false, channel_lockdown: false,
};

function channelFetch(actions: Record<string, unknown>[], caps = baseCapabilities) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = String(input);
    if (url.endsWith("/dashboard-extensions")) return jsonResponse(caps);
    if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
    if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
    if (url.endsWith("/channels/catalog")) return jsonResponse({ channels: [
      { id: "101", name: "general", type: 0, parent_id: null, position: 1 },
      { id: "102", name: "voice-lounge", type: 2, parent_id: null, position: 2 },
    ]});
    if (url.endsWith("/channels/actions") && init?.method === "POST") {
      actions.push(JSON.parse(String(init.body)) as Record<string, unknown>);
      return new Response(JSON.stringify({ job_id: actions.length, status: "queued" }), {
        status: 202, headers: { "Content-Type": "application/json" },
      });
    }
    throw new Error("Unexpected request: " + url);
  });
}

describe("Dashboard channel management", () => {
  it("queues a channel lock exactly once", async () => {
    const actions: Record<string, unknown>[] = [];
    const fetchMock = channelFetch(actions);
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    fireEvent.change(await screen.findByLabelText("Channel to lock or unlock"), { target: { value: "102" } });
    fireEvent.click(screen.getByRole("button", { name: "Lock channel" }));
    expect(await screen.findByText("Channel lock queued to Calypsa.")).toBeInTheDocument();
    expect(actions).toEqual([{ action: "lock", channel_id: "102" }]);
    expect(fetchMock.mock.calls.filter(([input, init]) =>
      String(input).endsWith("/channels/actions") && init?.method === "POST",
    )).toHaveLength(1);
  });

  it("queues a channel unlock exactly once", async () => {
    const actions: Record<string, unknown>[] = [];
    const fetchMock = channelFetch(actions);
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    fireEvent.change(await screen.findByLabelText("Channel to lock or unlock"), { target: { value: "102" } });
    fireEvent.click(screen.getByRole("button", { name: "Unlock channel" }));
    expect(await screen.findByText("Channel unlock queued to Calypsa.")).toBeInTheDocument();
    expect(actions).toEqual([{ action: "unlock", channel_id: "102" }]);
  });

  it("queues bounded text-channel slowmode exactly once", async () => {
    const actions: Record<string, unknown>[] = [];
    const fetchMock = channelFetch(actions);
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    fireEvent.change(await screen.findByLabelText("Text, announcement, forum or media channel"), { target: { value: "101" } });
    fireEvent.change(screen.getByLabelText("Slowmode seconds (0 disables)"), { target: { value: "120" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply slowmode" }));
    expect(await screen.findByText("Slowmode update queued to Calypsa.")).toBeInTheDocument();
    expect(actions).toEqual([{ action: "slowmode", channel_id: "101", slowmode_seconds: 120 }]);
  });

  it("gates lock and unlock buttons by server permission capabilities", async () => {
    const actions: Record<string, unknown>[] = [];
    const fetchMock = channelFetch(actions, { ...baseCapabilities, channel_lock: false, channel_unlock: false });
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByLabelText("Text, announcement, forum or media channel")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Lock channel" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Unlock channel" })).not.toBeInTheDocument();
  });

  it("requires the exact PURGE count before queueing a destructive action", async () => {
    const actions: Record<string, unknown>[] = [];
    const fetchMock = channelFetch(actions, { ...baseCapabilities, channel_purge: true });
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    fireEvent.change(await screen.findByLabelText("Text channel to purge"), { target: { value: "101" } });
    fireEvent.change(screen.getByLabelText("Maximum messages (1–100)"), { target: { value: "10" } });
    const button = screen.getByRole("button", { name: "Purge messages" });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Type PURGE 10 to confirm"), { target: { value: "PURGE" } });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Type PURGE 10 to confirm"), { target: { value: "PURGE 10" } });
    expect(button).toBeEnabled();
    fireEvent.click(button);
    expect(await screen.findByText("Purge of 10 message(s) queued to Calypsa.")).toBeInTheDocument();
    expect(actions).toEqual([{
      action: "purge", channel_id: "101", amount: 10, confirmation: "PURGE 10",
    }]);
  });

  it("does not show purge controls without the purge permission", async () => {
    const actions: Record<string, unknown>[] = [];
    const fetchMock = channelFetch(actions, { ...baseCapabilities, channel_purge: false });
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByLabelText("Channel to lock or unlock")).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Purge messages" })).not.toBeInTheDocument();
  });


  it("requires typed confirmation only for full server-wide lockdown", async () => {
    const actions: Record<string, unknown>[] = [];
    const fetchMock = channelFetch(actions, { ...baseCapabilities, channel_lockdown: true });
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));

    const fullButton = await screen.findByRole("button", { name: "Start full lockdown" });
    expect(fullButton).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Type LOCKDOWN FULL"), { target: { value: "LOCKDOWN" } });
    expect(fullButton).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Type LOCKDOWN FULL"), { target: { value: "LOCKDOWN FULL" } });
    fireEvent.click(fullButton);
    expect(await screen.findByText("Full server lockdown queued to Calypsa.")).toBeInTheDocument();

    fireEvent.change(await screen.findByLabelText("Global slowmode seconds (0 restores saved settings)"), { target: { value: "120" } });
    expect(screen.queryByLabelText("Type LOCKDOWN SLOW 120")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Apply global slowmode" }));
    expect(await screen.findByText("Server-wide slowmode queued to Calypsa.")).toBeInTheDocument();

    const reloadControls = await screen.findByRole("button", { name: "Load extended controls" });
    fireEvent.click(reloadControls);
    expect(await screen.findByRole("button", { name: "Disable server-wide lockdown" })).toBeInTheDocument();
    expect(screen.queryByLabelText("Type LOCKDOWN DISABLE")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Disable server-wide lockdown" }));
    expect(await screen.findByText("Disable server-wide lockdown queued to Calypsa.")).toBeInTheDocument();

    expect(actions).toEqual([
      { action: "lockdown_full", confirmation: "LOCKDOWN FULL" },
      { action: "lockdown_slow", slowmode_seconds: 120 },
      { action: "lockdown_disable" },
    ]);
  });

  it("hides server-wide lockdown controls without channels.lockdown", async () => {
    const actions: Record<string, unknown>[] = [];
    const fetchMock = channelFetch(actions, { ...baseCapabilities, channel_lockdown: false });
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByLabelText("Channel to lock or unlock")).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Full server lockdown" })).not.toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Global slowmode" })).not.toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Disable server-wide lockdown" })).not.toBeInTheDocument();
  });

});
