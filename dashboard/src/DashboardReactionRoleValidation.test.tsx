import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import DashboardExtensions from "./DashboardExtensions";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const jsonResponse = (value: unknown): Response => new Response(JSON.stringify(value), {
  status: 200,
  headers: { "Content-Type": "application/json" },
});

describe("Dashboard reaction role panel publishing", () => {
  it("blocks duplicate reaction emojis before creating a Discord panel", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse({
        community: false, community_suggest: false, community_report: false,
        community_poll: false, roles: true, security: false, audit_view: false,
        audit_manage: false, voice: false, warning_policy: false,
        mute_role: false, blacklist: false, allowlist: false,
      });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse({
        autorole: null, reaction_roles: [], reaction_panels: [], temporary_roles: [],
      });
      if (url.endsWith("/roles/catalog")) return jsonResponse({
        roles: [
          { id: "123", name: "Gamer", position: 5, color: 0 },
          { id: "124", name: "Artist", position: 4, color: 0 },
        ],
      });
      if (url.endsWith("/roles/channels")) return jsonResponse({
        channels: [{ id: "456", name: "role-panels", type: 0, parent_id: null, position: 1 }],
      });
      throw new Error("Unexpected request: " + url);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));

    const form = await screen.findByRole("form", { name: "Create reaction role panel" });
    fireEvent.change(within(form).getByLabelText("Post panel in"), { target: { value: "456" } });
    fireEvent.change(within(form).getByLabelText("Emoji 1"), { target: { value: "🎮" } });
    fireEvent.change(within(form).getByLabelText("Option label"), { target: { value: "Gamer" } });
    fireEvent.change(within(form).getByLabelText("Discord role"), { target: { value: "123" } });

    fireEvent.click(within(form).getByRole("button", { name: "Add option" }));
    const emojiInputs = within(form).getAllByLabelText(/Emoji /);
    const labels = within(form).getAllByLabelText("Option label");
    const roles = within(form).getAllByLabelText("Discord role");
    fireEvent.change(emojiInputs[1], { target: { value: "🎮" } });
    fireEvent.change(labels[1], { target: { value: "Second role" } });
    fireEvent.change(roles[1], { target: { value: "124" } });

    fireEvent.click(within(form).getByRole("button", { name: "Publish role panel" }));

    expect(await within(form).findByRole("alert")).toHaveTextContent(
      "Reaction emojis must be unique. Options 1 and 2 use the same emoji.",
    );
    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([input, init]) =>
        String(input).endsWith("/roles/reaction-panels") && init?.method === "POST",
      )).toBe(false);
    });
  });
  it("shows manual cleanup details when Discord cannot remove a failed publication placeholder", async () => {
    const cleanupGuidance = "Role panel publication failed and Discord could not remove the temporary message. "
      + "The inert placeholder may still exist in channel 456 with message ID 789. "
      + "Delete that message manually. No role mappings were committed.";
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse({
        community: false, community_suggest: false, community_report: false,
        community_poll: false, roles: true, security: false, audit_view: false,
        audit_manage: false, voice: false, warning_policy: false,
        mute_role: false, blacklist: false, allowlist: false,
      });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse({
        autorole: null, reaction_roles: [], reaction_panels: [], temporary_roles: [],
      });
      if (url.endsWith("/roles/catalog")) return jsonResponse({
        roles: [{ id: "123", name: "Gamer", position: 5, color: 0 }],
      });
      if (url.endsWith("/roles/channels")) return jsonResponse({
        channels: [{ id: "456", name: "role-panels", type: 0, parent_id: null, position: 1 }],
      });
      if (url.endsWith("/roles/reaction-panels") && init?.method === "POST") {
        return new Response(JSON.stringify({ detail: cleanupGuidance }), {
          status: 502,
          headers: { "Content-Type": "application/json" },
        });
      }
      throw new Error("Unexpected request: " + url);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));

    const form = await screen.findByRole("form", { name: "Create reaction role panel" });
    fireEvent.change(within(form).getByLabelText("Post panel in"), { target: { value: "456" } });
    fireEvent.change(within(form).getByLabelText("Emoji 1"), { target: { value: "🎮" } });
    fireEvent.change(within(form).getByLabelText("Option label"), { target: { value: "Gamer" } });
    fireEvent.change(within(form).getByLabelText("Discord role"), { target: { value: "123" } });
    fireEvent.click(within(form).getByRole("button", { name: "Publish role panel" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(cleanupGuidance);
    expect(fetchMock.mock.calls.filter(([input, init]) =>
      String(input).endsWith("/roles/reaction-panels") && init?.method === "POST",
    )).toHaveLength(1);
  });


  it("opens published panels directly in Discord and refuses malformed message IDs", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse({
        community: false, community_suggest: false, community_report: false,
        community_poll: false, roles: true, security: false, audit_view: false,
        audit_manage: false, voice: false, warning_policy: false,
        mute_role: false, blacklist: false, allowlist: false,
      });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse({
        autorole: null, reaction_roles: [], temporary_roles: [],
        reaction_panels: [
          {
            message_id: "789", channel_id: "456", panel_type: "buttons",
            selection_mode: "unique", options: [{ emoji: "🎮", role_id: "123" }],
            created_at: null,
          },
          {
            message_id: "not-a-snowflake", channel_id: "456", panel_type: "select",
            selection_mode: "multi", options: [{ emoji: "", role_id: "123" }],
            created_at: null,
          },
        ],
      });
      if (url.endsWith("/roles/catalog")) return jsonResponse({
        roles: [{ id: "123", name: "Gamer", position: 5, color: 0 }],
      });
      if (url.endsWith("/roles/channels")) return jsonResponse({
        channels: [{ id: "456", name: "role-panels", type: 0, parent_id: null, position: 1 }],
      });
      throw new Error("Unexpected request: " + url);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));

    const links = await screen.findAllByRole("link", { name: "Open in Discord ↗" });
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAttribute(
      "href",
      "https://discord.com/channels/100/456/789",
    );
    expect(links[0]).toHaveAttribute("target", "_blank");
    expect(links[0]).toHaveAttribute("rel", "noopener noreferrer");
  });

});
