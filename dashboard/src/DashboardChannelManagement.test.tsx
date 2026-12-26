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
  channel_slowmode: true,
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
    fireEvent.change(await screen.findByLabelText("Text channel"), { target: { value: "101" } });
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
    expect(await screen.findByLabelText("Text channel")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Lock channel" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Unlock channel" })).not.toBeInTheDocument();
  });
});
