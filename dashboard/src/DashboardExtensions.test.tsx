import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import DashboardExtensions from "./DashboardExtensions";
import DashboardOperations from "./DashboardOperations";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const jsonResponse = (value: unknown): Response => new Response(JSON.stringify(value), {
  status: 200,
  headers: { "Content-Type": "application/json" },
});

const capabilities = {
  community: false,
  community_suggest: false,
  community_report: false,
  community_poll: false,
  roles: true,
  security: false,
  audit_view: false,
  audit_manage: false,
  voice: false,
  warning_policy: false,
  mute_role: false,
  blacklist: false,
  allowlist: false,
};

const roleLifecycle = (autorole: string | null) => ({
  autorole,
  reaction_roles: [],
  reaction_panels: [],
  reaction_role_conflicts: [],
  temporary_roles: [],
  persisted_roles: [],
});

describe("DashboardExtensions guild isolation", () => {
  it("renders persisted role mappings and removes them", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse({ ...capabilities, community: false });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse({
        ...roleLifecycle(null),
        persisted_roles: [{ id: 1, user_id: "700", role_id: "800", created_by: "900", created_at: "2026-12-27T04:00:00Z" }],
      });
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [{ id: "800", name: "Member", position: 1, color: 0 }] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      if (url.endsWith("/channels/catalog")) return jsonResponse({ channels: [] });
      if (url.endsWith("/community")) return jsonResponse({ settings: null, suggestions: [], reports: [], polls: [], giveaways: [], tickets: [], afk: [], invites: [], invite_leaderboard: [] });
      if (url.endsWith("/community/ticket-panels?limit=25&page=1&status=active")) return jsonResponse({ items: "malformed", limit: "bad", page: "bad", status: "unknown", has_more: "yes" });
      if (url.endsWith("/community/ticket-panels?limit=25&page=1&status=all")) return jsonResponse({
        items: [{ id: 11, channel_id: "500", message_id: "600", created_by: "700", is_active: true, created_at: "2027-01-02T10:00:00Z" }],
        limit: 25, page: 1, status: "all", has_more: true,
      });
      if (url.endsWith("/community/ticket-panels?limit=25&page=2&status=all")) return jsonResponse({
        items: [{ id: 36, channel_id: "502", message_id: "602", created_by: "702", is_active: true, created_at: "2027-01-01T10:00:00Z" }],
        limit: 25, page: 2, status: "all", has_more: false,
      });
      if (url.includes("/community/ticket-panels?")) return jsonResponse({
        items: [{ id: 12, channel_id: "501", message_id: "601", created_by: "701", is_active: false, created_at: "2027-01-01T10:00:00Z" }],
        limit: 25, page: 1, status: "inactive", has_more: false,
      });
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/persisted") && init?.method === "POST") return jsonResponse({ id: 2, user_id: "701", role_id: "800" });
      if (url.includes("/roles/persisted?user_id=700&role_id=800") && init?.method === "DELETE") return jsonResponse({ cleared: true });
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardExtensions guildId="123" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByText("Member 700 → Member")).toBeInTheDocument();
    const persistedList = screen.getByRole("list", { name: "Persisted role mappings" });
    fireEvent.click(within(persistedList).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/roles/persisted?user_id=700&role_id=800"),
      expect.objectContaining({ method: "DELETE" }),
    ));
  });

  it("loads and saves welcome, leave and boost settings for the selected server", async () => {
    const communitySettings = {
      suggestion_channel_id: null,
      report_channel_id: null,
      welcome_channel_id: "300",
      welcome_message: "Welcome {mention} to {server}",
      welcome_dm_message: "Hello {user}",
      welcome_include_bots: false,
      leave_channel_id: "301",
      leave_message: "{user} left {server}",
      boost_channel_id: "302",
      boost_message: "Thanks {mention} for boosting!",
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse({ ...capabilities, community: true });
      if (url.endsWith("/social")) return jsonResponse({
        counters: [], custom_commands: [],
        starboard: { enabled: false, channel_id: null, emoji: "⭐", threshold: 3 },
        sticky: [],
      });
      if (url.endsWith("/channels/catalog")) return jsonResponse({ channels: [] });
      if (url.endsWith("/community")) return jsonResponse({
        settings: communitySettings, suggestions: [], reports: [], polls: [], giveaways: [], tickets: [], afk: [],
        ticket_panels: Array.from({ length: 25 }, (_, index) => ({ id: 11 + index, channel_id: "500", message_id: String(600 + index), created_by: "700", is_active: true, created_at: "2027-01-02T10:00:00Z" })),
        invites: [{
          member_id: "400", inviter_id: "401", invite_code: "InviteCode1",
          source: "invite", joined_at: "2026-12-26T12:00:00Z",
          account_created_at: "2024-01-01T00:00:00Z",
          account_age_days_at_join: 1090, new_account_at_join: false,
        }, {
          member_id: "402", inviter_id: null, invite_code: null,
          source: "unknown", joined_at: "2026-12-26T12:00:00Z",
          account_created_at: "2026-12-25T12:00:00Z",
          account_age_days_at_join: 1, new_account_at_join: true,
        }],
        invite_leaderboard: [{ inviter_id: "401", invite_count: 1 }],
      });
      if (url.endsWith("/community/ticket-panels?limit=25&page=1&status=active")) return jsonResponse({ items: "malformed", limit: "bad", page: "bad", status: "unknown", has_more: "yes" });
      if (url.endsWith("/community/ticket-panels?limit=25&page=1&status=all")) return jsonResponse({
        items: [{ id: 11, channel_id: "500", message_id: "600", created_by: "700", is_active: true, created_at: "2027-01-02T10:00:00Z" }],
        limit: 25, page: 1, status: "all", has_more: true,
      });
      if (url.endsWith("/community/ticket-panels?limit=25&page=2&status=all")) return jsonResponse({
        items: [{ id: 36, channel_id: "502", message_id: "602", created_by: "702", is_active: true, created_at: "2027-01-01T10:00:00Z" }],
        limit: 25, page: 2, status: "all", has_more: false,
      });
      if (url.includes("/community/ticket-panels?")) return jsonResponse({
        items: [{ id: 12, channel_id: "501", message_id: "601", created_by: "701", is_active: false, created_at: "2027-01-01T10:00:00Z" }],
        limit: 25, page: 1, status: "inactive", has_more: false,
      });
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleLifecycle(null));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      if (url.endsWith("/community/settings") && init?.method === "PUT") return jsonResponse(communitySettings);
      throw new Error("Unexpected Dashboard Extensions request: " + url);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByLabelText("Welcome channel ID")).toHaveValue("300");
    expect(await screen.findByText("Member 400")).toBeInTheDocument();
    expect(await screen.findByText("Persistent ticket panels")).toBeInTheDocument();
    expect(await screen.findByText("Ticket panel #11 · Active")).toBeInTheDocument();
    await waitFor(() => expect(fetchMock.mock.calls.some(([input]) =>
      String(input).endsWith("/community/ticket-panels?limit=25&page=1&status=all")
    )).toBe(true));
    expect(screen.getAllByRole("link", { name: "Open panel message" })[0]).toHaveAttribute(
      "href", "https://discord.com/channels/100/500/600",
    );
    await waitFor(() => expect(screen.getByRole("button", { name: "Next ticket panel page" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Next ticket panel page" }));
    expect(await screen.findByText("Ticket panel #36 · Active")).toBeInTheDocument();
    expect(within(screen.getByRole("group", { name: "Ticket panel pagination" })).getByText("Page 2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next ticket panel page" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Previous ticket panel page" }));
    expect(await screen.findByText("Ticket panel #11 · Active")).toBeInTheDocument();
    expect(within(screen.getByRole("group", { name: "Ticket panel pagination" })).getByText("Page 1")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Ticket panel status filter"), { target: { value: "inactive" } });
    expect(await screen.findByText("Ticket panel #12 · Inactive")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Deactivate panel" })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Ticket panel status filter"), { target: { value: "active" } });
    expect(await screen.findByText("Ticket panel response was invalid. Refresh and try again.")).toBeInTheDocument();
    expect(screen.queryByText("No persistent ticket panels match this filter.")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next ticket panel page" })).toBeDisabled();
    expect(within(screen.getByRole("group", { name: "Ticket panel pagination" })).getByText("Page 1")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([input]) =>
      String(input).endsWith("/community/ticket-panels?limit=25&page=1&status=inactive")
    )).toBe(true);
    expect(screen.getByText("Inviter 401 · Code InviteCode1 · invite")).toBeInTheDocument();
    expect(await screen.findByText("#1 · Member 401")).toBeInTheDocument();
    expect(screen.getByText("1 confirmed invite")).toBeInTheDocument();
    expect(screen.getByText(/New account \(1 day old at join\)/)).toBeInTheDocument();
    expect(screen.getByLabelText("Welcome message")).toHaveValue("Welcome {mention} to {server}");
    expect(screen.getByLabelText("Optional welcome DM")).toHaveValue("Hello {user}");
    expect(screen.getByLabelText("Leave channel ID")).toHaveValue("301");
    expect(screen.getByLabelText("Leave message")).toHaveValue("{user} left {server}");
    expect(screen.getByLabelText("Boost channel ID")).toHaveValue("302");
    expect(screen.getByLabelText("Boost message")).toHaveValue("Thanks {mention} for boosting!");

    fireEvent.change(screen.getByLabelText("Welcome message"), { target: { value: "Hello {user}!" } });
    fireEvent.click(screen.getByRole("button", { name: "Save community and greeting settings" }));
    await waitFor(() => {
      const saveCall = fetchMock.mock.calls.find(([input, init]) =>
        String(input).endsWith("/community/settings") && init?.method === "PUT"
      );
      expect(saveCall).toBeDefined();
      const body = JSON.parse(String(saveCall?.[1]?.body));
      expect(body.welcome_message).toBe("Hello {user}!");
      expect(body.welcome_channel_id).toBe("300");
      expect(body.leave_message).toBe("{user} left {server}");
      expect(body.boost_channel_id).toBe("302");
    });
  });

  it("pages and filters ticket history without exposing transcript contents", async () => {
    let currentTicketSettings = {
      category_id: "400", staff_role_id: "500", transcript_channel_id: "600",
      updated_by: "42", updated_at: "2027-01-02T10:00:00Z",
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse({ ...capabilities, community: true });
      if (url.endsWith("/social")) return jsonResponse({ counters: [], custom_commands: [], starboard: null, sticky: [] });
      if (url.endsWith("/community")) return jsonResponse({
        settings: {
          suggestion_channel_id: null, report_channel_id: null, welcome_channel_id: null,
          welcome_message: null, welcome_dm_message: null, welcome_include_bots: false,
          leave_channel_id: null, leave_message: null, boost_channel_id: null, boost_message: null,
        },
        suggestions: [], reports: [], polls: [], giveaways: [], tickets: [], afk: [],
        ticket_panels: [], ticket_settings: currentTicketSettings,
        ticket_summary: { open_tickets: 7, closed_tickets: 12, other_tickets: 1, active_panels: 2, inactive_panels: 3 },
        invites: [], invite_leaderboard: [],
      });
      if (url.endsWith("/community/tickets/settings") && init?.method === "PUT") {
        currentTicketSettings = JSON.parse(String(init.body ?? "{}"));
        return jsonResponse({ ...currentTicketSettings, updated_by: "42", updated_at: "2027-01-02T10:01:00Z" });
      }
      if (url.endsWith("/community/tickets?limit=25&page=1&status=all")) return jsonResponse({
        items: [
          { id: 10, channel_id: "500", opener_id: "700", status: "open", closed_by: null, created_at: "2027-01-02T10:00:00Z", closed_at: null, has_transcript: false },
          { id: 9, channel_id: "499", opener_id: "701", status: "closed", closed_by: "702", created_at: "2027-01-01T10:00:00Z", closed_at: "2027-01-02T09:00:00Z", has_transcript: true },
        ],
        limit: 25, page: 1, status: "all", member_id: null, has_more: true,
      });
      if (url.endsWith("/community/tickets?limit=25&page=1&status=closed")) return jsonResponse({
        items: [{ id: 9, channel_id: "499", opener_id: "701", status: "closed", closed_by: "702", created_at: "2027-01-01T10:00:00Z", closed_at: "2027-01-02T09:00:00Z", has_transcript: true }],
        limit: 25, page: 1, status: "closed", member_id: null, has_more: true,
      });
      if (url.endsWith("/community/tickets?limit=25&page=1&status=closed&member_id=701")) return jsonResponse({
        items: [{ id: 9, channel_id: "499", opener_id: "701", status: "closed", closed_by: "702", created_at: "2027-01-01T10:00:00Z", closed_at: "2027-01-02T09:00:00Z", has_transcript: true }],
        limit: 25, page: 1, status: "closed", member_id: "701", has_more: true,
      });
      if (url.endsWith("/community/tickets?limit=25&page=2&status=closed&member_id=701")) return jsonResponse({
        items: [{ id: 8, channel_id: "498", opener_id: "701", status: "closed", closed_by: "703", created_at: "2026-12-31T10:00:00Z", closed_at: "2027-01-01T09:00:00Z", has_transcript: false }],
        limit: 25, page: 2, status: "closed", member_id: "701", has_more: false,
      });
      if (url.endsWith("/community/ticket-panels?limit=25&page=1&status=all")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", has_more: false });
      if (url.endsWith("/channels/catalog")) return jsonResponse({ channels: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleLifecycle(null));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      throw new Error("Unexpected Dashboard Extensions request: " + url);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByText("Ticket #10 · open")).toBeInTheDocument();
    expect(await screen.findByText("Ticket #9 · closed")).toBeInTheDocument();
    expect(screen.getByText(/Closed by 702 · Closed /)).toBeInTheDocument();
    expect(screen.getByText("Transcript retained")).toBeInTheDocument();
    expect(screen.queryByText(/PRIVATE TRANSCRIPT/)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Ticket category ID")).toHaveValue("400");
    expect(screen.getByLabelText("Ticket staff role ID")).toHaveValue("500");
    expect(screen.getByLabelText("Transcript channel ID")).toHaveValue("600");
    const summary = screen.getByRole("group", { name: "Ticket operations summary" });
    expect(summary).toHaveTextContent("7 open tickets");
    expect(summary).toHaveTextContent("12 closed tickets");
    expect(summary).toHaveTextContent("1 other ticket");
    expect(summary).toHaveTextContent("2 active panels");
    expect(summary).toHaveTextContent("3 inactive panels");

    fireEvent.change(screen.getByLabelText("Ticket status filter"), { target: { value: "closed" } });
    expect(await screen.findByText("Ticket #9 · closed")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Ticket opener Discord ID"), { target: { value: "701" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Next ticket page" })).toBeEnabled());
    expect(screen.queryByText("Ticket #10 · open")).not.toBeInTheDocument();
    expect(within(screen.getByRole("group", { name: "Ticket inventory pagination" })).getByText("Page 1")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next ticket page" }));
    expect(await screen.findByText("Ticket #8 · closed")).toBeInTheDocument();
    expect(within(screen.getByRole("group", { name: "Ticket inventory pagination" })).getByText("Page 2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next ticket page" })).toBeDisabled();
    expect(fetchMock.mock.calls.some(([input]) =>
      String(input).endsWith("/community/tickets?limit=25&page=1&status=closed&member_id=701")
    )).toBe(true);

    fireEvent.change(screen.getByLabelText("Transcript channel ID"), { target: { value: "601" } });
    fireEvent.click(screen.getByRole("button", { name: "Save ticket settings" }));
    await waitFor(() => expect(currentTicketSettings).toEqual({
      category_id: "400", staff_role_id: "500", transcript_channel_id: "601",
    }));
    await waitFor(() => expect(screen.getByLabelText("Transcript channel ID")).toHaveValue("601"));
  });

  it("publishes a persistent ticket panel from the selected text channel", async () => {
    let published = false;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse({ ...capabilities, community: true });
      if (url.endsWith("/social")) return jsonResponse({ counters: [], custom_commands: [], starboard: null, sticky: [] });
      if (url.endsWith("/community")) return jsonResponse({
        settings: {
          suggestion_channel_id: null, report_channel_id: null, welcome_channel_id: null,
          welcome_message: null, welcome_dm_message: null, welcome_include_bots: false,
          leave_channel_id: null, leave_message: null, boost_channel_id: null, boost_message: null,
        },
        suggestions: [], reports: [], polls: [], giveaways: [], tickets: [], afk: [],
        ticket_panels: [], invites: [], invite_leaderboard: [],
      });
      if (url.endsWith("/community/ticket-panels") && init?.method === "POST") {
        published = true;
        return jsonResponse({ panel_id: 22, channel_id: "123", message_id: "456", is_active: true });
      }
      if (url.endsWith("/community/ticket-panels?limit=25&page=1&status=all")) return jsonResponse({
        items: published ? [{ id: 22, channel_id: "123", message_id: "456", created_by: "42", is_active: true, created_at: "2027-01-02T10:00:00Z" }] : [],
        limit: 25, page: 1, status: "all", has_more: false,
      });
      if (url.endsWith("/channels/catalog")) return jsonResponse({ channels: [{ id: "123", name: "support", type: 0, parent_id: null, position: 1 }] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleLifecycle(null));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      throw new Error("Unexpected Dashboard Extensions request: " + url);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByText("Persistent ticket panels")).toBeInTheDocument();
    expect(screen.getByLabelText("Ticket panel channel")).toHaveValue("123");
    fireEvent.click(screen.getByRole("button", { name: "Publish ticket panel" }));
    expect(await screen.findByText("Ticket panel #22 published successfully.")).toBeInTheDocument();
    await waitFor(() => {
      const calls = fetchMock.mock.calls.filter(([input, init]) =>
        String(input).endsWith("/community/ticket-panels") && init?.method === "POST"
      );
      expect(calls).toHaveLength(1);
      expect(JSON.parse(String(calls[0][1]?.body))).toEqual({ channel_id: "123" });
    });
    expect(await screen.findByText("Ticket panel #22 · Active")).toBeInTheDocument();
  });

  it("does not retry a ticket-panel publish after an uncertain API response", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse({ ...capabilities, community: true });
      if (url.endsWith("/social")) return jsonResponse({ counters: [], custom_commands: [], starboard: null, sticky: [] });
      if (url.endsWith("/community")) return jsonResponse({
        settings: {
          suggestion_channel_id: null, report_channel_id: null, welcome_channel_id: null,
          welcome_message: null, welcome_dm_message: null, welcome_include_bots: false,
          leave_channel_id: null, leave_message: null, boost_channel_id: null, boost_message: null,
        },
        suggestions: [], reports: [], polls: [], giveaways: [], tickets: [], afk: [],
        ticket_panels: [], invites: [], invite_leaderboard: [],
      });
      if (url.endsWith("/community/ticket-panels") && init?.method === "POST") {
        return new Response(JSON.stringify({ detail: "Discord's response to publishing was uncertain. Check the selected channel before trying again." }), {
          status: 503, headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/community/ticket-panels?limit=25&page=1&status=all")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", has_more: false });
      if (url.endsWith("/channels/catalog")) return jsonResponse({ channels: [{ id: "123", name: "support", type: 0, parent_id: null, position: 1 }] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleLifecycle(null));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      throw new Error("Unexpected Dashboard Extensions request: " + url);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByText("Persistent ticket panels")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Publish ticket panel" }));
    expect(await screen.findByText(/Discord's response to publishing was uncertain/)).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([input, init]) =>
      String(input).endsWith("/community/ticket-panels") && init?.method === "POST"
    )).toHaveLength(1);
  });

  it("deactivates an active ticket panel and explains when Discord message cleanup fails", async () => {
    let deactivated = false;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse({ ...capabilities, community: true });
      if (url.endsWith("/community")) return jsonResponse({
        settings: {
          suggestion_channel_id: null, report_channel_id: null, welcome_channel_id: null,
          welcome_message: null, welcome_dm_message: null, welcome_include_bots: false,
          leave_channel_id: null, leave_message: null, boost_channel_id: null, boost_message: null,
        },
        suggestions: [], reports: [], polls: [], giveaways: [], tickets: [], afk: [],
        ticket_panels: [], invites: [], invite_leaderboard: [],
      });
      if (url.endsWith("/community/ticket-panels/22") && init?.method === "DELETE") {
        deactivated = true;
        return jsonResponse({ panel_id: 22, is_active: false, changed: true, message_updated: false });
      }
      if (url.endsWith("/community/ticket-panels?limit=25&page=1&status=all")) return jsonResponse({
        items: [{
          id: 22, channel_id: "500", message_id: "600", created_by: "700",
          is_active: !deactivated, created_at: "2027-01-02T10:00:00Z",
        }],
        limit: 25, page: 1, status: "all", has_more: false,
      });
      if (url.endsWith("/social")) return jsonResponse({ counters: [], custom_commands: [], starboard: null, sticky: [] });
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleLifecycle(null));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels") || url.endsWith("/channels/catalog")) return jsonResponse({ channels: [] });
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByText("Ticket panel #22 · Active")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Deactivate panel" }));
    expect(await screen.findByText(
      "Ticket panel deactivated. Discord could not update the retained message; its button no longer opens tickets.",
    )).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/community/ticket-panels/22"),
      expect.objectContaining({ method: "DELETE" }),
    );
    expect(await screen.findByText("Ticket panel #22 · Inactive")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Deactivate panel" })).not.toBeInTheDocument();
  });

  it("shows the empty ticket-panel state when the API returns a valid empty page", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse({ ...capabilities, community: true });
      if (url.endsWith("/community")) return jsonResponse({
        settings: {
          suggestion_channel_id: null, report_channel_id: null, welcome_channel_id: null,
          welcome_message: null, welcome_dm_message: null, welcome_include_bots: false,
          leave_channel_id: null, leave_message: null, boost_channel_id: null, boost_message: null,
        },
        suggestions: [], reports: [], polls: [], giveaways: [], tickets: [], afk: [],
        ticket_panels: [], invites: [], invite_leaderboard: [],
      });
      if (url.endsWith("/community/ticket-panels?limit=25&page=1&status=all")) return jsonResponse({
        items: [], limit: 25, page: 1, status: "all", has_more: false,
      });
      if (url.endsWith("/social")) return jsonResponse({
        counters: [], custom_commands: [], starboard: null, sticky: [],
      });
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleLifecycle(null));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels") || url.endsWith("/channels/catalog")) return jsonResponse({ channels: [] });
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByText("No persistent ticket panels match this filter.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next ticket panel page" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Previous ticket panel page" })).toBeDisabled();
  });

  it("retries transient GET failures but never replays a role mutation", async () => {
    let lifecycleAttempts = 0;
    let mutationAttempts = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse(capabilities);
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) {
        lifecycleAttempts += 1;
        if (lifecycleAttempts === 1) {
          return new Response(JSON.stringify({ detail: "temporary upstream failure" }), {
            status: 502,
            headers: { "Content-Type": "application/json" },
          });
        }
        return jsonResponse(roleLifecycle("role-after-retry"));
      }
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      if (url.endsWith("/roles/autorole") && init?.method === "PUT") {
        mutationAttempts += 1;
        return new Response(JSON.stringify({ detail: "temporary upstream failure" }), {
          status: 502,
          headers: { "Content-Type": "application/json" },
        });
      }
      throw new Error("Unexpected Dashboard Extensions request: " + url);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByLabelText("Autorole role ID")).toHaveValue("role-after-retry");
    expect(lifecycleAttempts).toBe(2);

    fireEvent.change(screen.getByLabelText("Autorole role ID"), { target: { value: "role-to-assign" } });
    fireEvent.click(screen.getByRole("button", { name: "Set autorole" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("temporary upstream failure");
    expect(mutationAttempts).toBe(1);
  });


  it("discards stale responses and reloads role controls when the selected server changes", async () => {
    let resolveFirstGuildRoles!: (response: Response) => void;
    const firstGuildRoles = new Promise<Response>((resolve) => {
      resolveFirstGuildRoles = resolve;
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/100/dashboard-extensions") || url.endsWith("/200/dashboard-extensions")) {
        return jsonResponse(capabilities);
      }
      if (url.endsWith("/100/moderation/stats") || url.endsWith("/200/moderation/stats")) {
        return jsonResponse({ rows: [] });
      }
      if (url.endsWith("/100/dashboard-extensions/jobs") || url.endsWith("/200/dashboard-extensions/jobs")) {
        return jsonResponse({ jobs: [] });
      }
      if (url.endsWith("/100/roles/lifecycle")) return firstGuildRoles;
      if (url.endsWith("/200/roles/lifecycle")) return jsonResponse(roleLifecycle("role-from-server-200"));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      throw new Error("Unexpected Dashboard Extensions request: " + url);
    });
    vi.stubGlobal("fetch", fetchMock);

    const view = render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));

    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith("/100/roles/lifecycle"))).toBe(true);
    });

    // Switch while the first server's role catalogue is still in flight.
    view.rerender(<DashboardExtensions guildId="200" />);

    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith("/200/roles/lifecycle"))).toBe(true);
    });
    await waitFor(() => {
      expect(screen.getByLabelText("Autorole role ID")).toHaveValue("role-from-server-200");
    });

    // A late response from server 100 must not overwrite server 200's state.
    resolveFirstGuildRoles(jsonResponse(roleLifecycle("stale-role-from-server-100")));
    await waitFor(() => {
      expect(screen.getByLabelText("Autorole role ID")).toHaveValue("role-from-server-200");
    });
    expect(screen.queryByDisplayValue("stale-role-from-server-100")).not.toBeInTheDocument();
  });

  it("warns managers when a legacy reaction mapping conflicts with a published role panel", async () => {
    const roleData = {
      ...roleLifecycle(null),
      reaction_roles: [
        ...Array.from({ length: 12 }, (_unused, index) => ({
          id: index + 1,
          channel_id: "223456789012345678",
          message_id: String(523456789012345678 + index),
          emoji: "🎮" + index,
          role_id: String(623456789012345678 + index),
        })),
        {
          id: 71,
          channel_id: "223456789012345678",
          message_id: "123456789012345678",
          emoji: "✅",
          role_id: "323456789012345678",
        },
      ],
      reaction_panels: [{
        message_id: "123456789012345678",
        channel_id: "223456789012345678",
        panel_type: "reaction" as const,
        selection_mode: "multi" as const,
        options: [{ emoji: "✅", role_id: "423456789012345678" }],
        created_at: null,
      }],
      reaction_role_conflicts: [{
        legacy_mapping_id: 71,
        message_id: "123456789012345678",
        channel_id: "223456789012345678",
        emoji: "✅",
        legacy_role_id: "323456789012345678",
        panel_role_id: "423456789012345678",
      }],
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse(capabilities);
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleData);
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      throw new Error("Unexpected Dashboard Extensions request: " + url);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));

    const warning = await screen.findByRole("alert");
    expect(warning).toHaveTextContent("Conflicting reaction-role mappings need attention");
    expect(warning).toHaveTextContent("Calypsa now refuses the ambiguous reaction");
    expect(warning).toHaveTextContent("legacy role 323456789012345678");
    expect(warning).toHaveTextContent("panel role 423456789012345678");
    // Conflicting rows remain removable even when they fall beyond the normal 12-row preview.
    expect(screen.getAllByRole("button", { name: "Remove mapping" })).toHaveLength(13);
    expect(screen.getByText("Message 123456789012345678 · Channel 223456789012345678")).toBeInTheDocument();
  });


  it("keeps a disabled role panel available for retry when Discord message deletion fails", async () => {
    let deleteAttempts = 0;
    const panelMessageId = "123456789012345678";
    const roleData = {
      autorole: null,
      reaction_roles: [],
      reaction_panels: [{
        message_id: panelMessageId,
        channel_id: "223456789012345678",
        panel_type: "reaction" as const,
        selection_mode: "multi" as const,
        options: [{ emoji: "✅", role_id: "323456789012345678" }],
        created_at: null,
      }],
      temporary_roles: [],
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse(capabilities);
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleData);
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      if (url.endsWith("/roles/reaction-panels/" + panelMessageId) && init?.method === "DELETE") {
        deleteAttempts += 1;
        if (deleteAttempts === 1) {
          return new Response(JSON.stringify({
            detail: "The role panel was disabled and its mappings were deleted, but Discord could not remove the message. Try Delete panel again; if Discord remains unavailable, delete that message manually.",
          }), { status: 502, headers: { "Content-Type": "application/json" } });
        }
        return jsonResponse({ deleted: true, message_id: panelMessageId });
      }
      throw new Error("Unexpected Dashboard Extensions request: " + url);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByText("Channel 223456789012345678 · Message " + panelMessageId + " · 1 options")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Delete panel" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Try Delete panel again");
    expect(screen.getByText("Channel 223456789012345678 · Message " + panelMessageId + " · 1 options")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Delete panel" }));
    expect(await screen.findByText("Role panel deleted from Discord.")).toBeInTheDocument();
    await waitFor(() => expect(deleteAttempts).toBe(2));
    expect(fetchMock.mock.calls.filter(([input, init]) =>
      String(input).endsWith("/roles/reaction-panels/" + panelMessageId) && init?.method === "DELETE"
    )).toHaveLength(2);
  });

});

describe("Dashboard massban approval bypass", () => {
  it("requires a distinct typed confirmation before queueing immediate execution", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/massban-requests") && init?.method === "POST") {
        return jsonResponse({
          request_id: 81, status: "approved", target_count: 1,
          message: "Approval bypass authorized; execution was queued for the Calypsa bot.",
        });
      }
      if (url.endsWith("/massban-requests")) return jsonResponse({ requests: [] });
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardOperations
      guildId="100"
      canManageBackups={false}
      canManageAutomation={false}
      canSchedule={false}
      canRequestSchedule={false}
      canApproveSchedules={false}
      canRequestMassban={true}
      canReviewMassban={false}
      canExecuteMassban={true}
      canBypassMassban={true}
      canViewCaseNotes={false}
      canAddCaseNotes={false}
      canModerateWarn={false}
      canModerateTimeout={false}
      canModerateKick={false}
      canModerateBan={false}
      canModerateSoftban={false}
      canManageDiscordRoles={false}
    />);
    fireEvent.click(screen.getByRole("button", { name: "Open operations" }));
    const targets = await screen.findByPlaceholderText("123456789012345678, 234567890123456789");
    fireEvent.change(targets, { target: { value: "123456789012345678" } });
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Confirmed raid" } });
    const bypass = screen.getByRole("checkbox", { name: /Bypass independent approval/ });
    fireEvent.click(bypass);
    const confirmation = screen.getByLabelText("Type EXECUTE MASSBAN to queue execution");
    fireEvent.change(confirmation, { target: { value: "REQUEST MASSBAN" } });
    expect(screen.getByRole("button", { name: "Queue immediate execution" })).toBeDisabled();
    fireEvent.change(confirmation, { target: { value: "EXECUTE MASSBAN" } });
    const submit = screen.getByRole("button", { name: "Queue immediate execution" });
    expect(submit).toBeEnabled();
    fireEvent.click(submit);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/massban-requests"),
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          target_user_ids: ["123456789012345678"],
          reason: "Confirmed raid",
          confirmation: "EXECUTE MASSBAN",
        }),
      }),
    ));
  });
});


describe("Dashboard audit reliability alert settings", () => {
  const auditCapabilities = {
    ...capabilities,
    audit_view: true,
    audit_manage: true,
  };
  const auditData = {
    settings: {
      log_channel_id: "555",
      enabled: true,
      retention_days: 730,
      reliability_alerts_enabled: true,
      reliability_cooldown_seconds: 1800,
      reliability_reservation: { state: "not reserved", age_seconds: null, lease_seconds: 180 },
    },
    stats: {
      statuses: { pending: 2, processing: 1, failed: 3, delivered: 4 },
      failures: { forbidden: 2, rate_limited: 1 },
      attempts: { failed: 3, retry_scheduled: 2 },
      total: 10,
      failure_rate_percent: 30,
      pending_age_seconds: 95,
      processing_age_seconds: 145,
      alerts: ["terminal_failures", "pending_backlog", "stalled_processing"],
    },
    failed: [],
  };

  it("normalizes unknown audit categories, statuses and outcomes before rendering", async () => {
    const unsafeAuditData = {
      ...auditData,
      stats: {
        ...auditData.stats,
        statuses: { failed: 1, secret_status: 2 },
        failures: { forbidden: 1, "secret_exception:password": 3, http_429_retry_exhausted: 2, http_999: 4 },
        attempts: { failed: 1, secret_outcome: 2 },
      },
      failed: [{ id: 77, channel_id: "555", status: "secret_status", attempts: 2,
        failure: "secret_exception:password", created_at: "2027-01-01T10:00:00Z", available_at: null }],
    };
    const diagnostics = {
      outbox_id: 77, channel_id: "555", status: "secret_status", attempts: 2,
      failure_category: "secret_exception:password", created_at: "2027-01-01T10:00:00Z",
      available_at: null, delivered_at: null,
      history: [{ id: 9, attempt_number: 1, outcome: "secret_outcome",
        failure_category: "secret_exception:password", retry_delay_seconds: null,
        started_at: "2027-01-01T10:00:00Z", finished_at: null }],
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse(auditCapabilities);
      if (url.endsWith("/audit/operations")) return jsonResponse(unsafeAuditData);
      if (url.endsWith("/audit/notifications/77/diagnostics")) return jsonResponse(diagnostics);
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleLifecycle(null));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByText("Notification #77 · unknown")).toBeInTheDocument();
    expect(screen.getByText("unknown: 7")).toBeInTheDocument();
    expect(screen.getByText("http_429_retry_exhausted: 2")).toBeInTheDocument();
    expect(screen.getByText("unknown: 2")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "View delivery attempts for notification 77" }));
    expect(await screen.findByText("Attempt 1 · unknown")).toBeInTheDocument();
    expect(screen.getByText("Current status: unknown · Available: Unknown")).toBeInTheDocument();
    expect(screen.queryByText(/secret_exception|secret_status|secret_outcome|password/)).not.toBeInTheDocument();
  });

  it("rejects malformed audit statistic counts instead of silently dropping them", async () => {
    const malformedAuditData = {
      ...auditData,
      stats: { ...auditData.stats, statuses: { failed: 1.5 } },
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse(auditCapabilities);
      if (url.endsWith("/audit/operations")) return jsonResponse(malformedAuditData);
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleLifecycle(null));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByText("Audit statistics count is invalid.")).toBeInTheDocument();
  });

  it("loads bounded delivery diagnostics on demand without exposing retry controls to logs.view-only users", async () => {
    const failedAuditData = {
      ...auditData,
      failed: [{ id: 77, channel_id: "555", status: "failed", attempts: 2, failure: "forbidden", created_at: "2027-01-01T10:00:00Z", available_at: null }],
    };
    const diagnostics = {
      outbox_id: 77, channel_id: "555", status: "failed", attempts: 2,
      failure_category: "forbidden", created_at: "2027-01-01T10:00:00Z",
      available_at: null, delivered_at: null,
      history: [{ id: 9, attempt_number: 2, outcome: "failed", failure_category: "forbidden",
        retry_delay_seconds: 30, started_at: "2027-01-01T10:00:00Z", finished_at: "2027-01-01T10:00:02Z" }],
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse({ ...auditCapabilities, audit_manage: false });
      if (url.endsWith("/audit/operations")) return jsonResponse(failedAuditData);
      if (url.endsWith("/audit/notifications/77/diagnostics")) return jsonResponse(diagnostics);
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleLifecycle(null));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByText("Notification #77 · forbidden")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "View delivery attempts for notification 77" }));
    expect(await screen.findByText("Attempt 2 · failed")).toBeInTheDocument();
    expect(screen.getByText("Retry delay: 30s")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(expect.stringContaining("/audit/notifications/77/diagnostics"), expect.anything());
    expect(screen.queryByText(/serialized payload/i)).not.toBeInTheDocument();
  });

  it("clears cached delivery diagnostics when the selected guild changes", async () => {
    const failedAuditData = {
      ...auditData,
      failed: [{ id: 77, channel_id: "555", status: "failed", attempts: 2, failure: "forbidden", created_at: "2027-01-01T10:00:00Z", available_at: null }],
    };
    const guild100Diagnostics = {
      outbox_id: 77, channel_id: "555", status: "failed", attempts: 2,
      failure_category: "forbidden", created_at: "2027-01-01T10:00:00Z",
      available_at: null, delivered_at: null,
      history: [{ id: 9, attempt_number: 2, outcome: "failed", failure_category: "forbidden",
        retry_delay_seconds: 30, started_at: "2027-01-01T10:00:00Z", finished_at: "2027-01-01T10:00:02Z" }],
    };
    const guild200Diagnostics = {
      ...guild100Diagnostics,
      history: [{ id: 10, attempt_number: 1, outcome: "retry_scheduled", failure_category: "not_found",
        retry_delay_seconds: 60, started_at: "2027-01-01T11:00:00Z", finished_at: null }],
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse(auditCapabilities);
      if (url.endsWith("/audit/operations")) return jsonResponse(failedAuditData);
      if (url.endsWith("/audit/notifications/77/diagnostics")) {
        return jsonResponse(url.includes("/guilds/100/") ? guild100Diagnostics : guild200Diagnostics);
      }
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleLifecycle(null));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    const { rerender } = render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByText("Notification #77 · forbidden")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "View delivery attempts for notification 77" }));
    expect(await screen.findByText("Attempt 2 · failed")).toBeInTheDocument();

    rerender(<DashboardExtensions guildId="200" />);
    expect(await screen.findByText("Notification #77 · forbidden")).toBeInTheDocument();
    expect(screen.queryByText("Attempt 2 · failed")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "View delivery attempts for notification 77" }));
    expect(await screen.findByText("Attempt 1 · retry_scheduled")).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([input]) => String(input).endsWith("/audit/notifications/77/diagnostics"))).toHaveLength(2);
  });

  it("hydrates and saves reliability-alert controls independently from audit destination and retention", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse(auditCapabilities);
      if (url.endsWith("/audit/operations")) return jsonResponse(auditData);
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleLifecycle(null));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));

    expect(await screen.findByLabelText("Audit log channel ID")).toHaveValue("555");
    expect(screen.getByLabelText("Retention days (0 disables)")).toHaveValue(730);
    expect(screen.getByText("Pending: 2")).toBeInTheDocument();
    expect(screen.getByText("Processing: 1")).toBeInTheDocument();
    expect(screen.getByText("Failed: 3")).toBeInTheDocument();
    expect(screen.getByText("Delivered: 4")).toBeInTheDocument();
    expect(screen.getByText("Total: 10")).toBeInTheDocument();
    expect(screen.getByText("Failure rate: 30%")).toBeInTheDocument();
    expect(screen.getByText("Oldest pending: 1m 35s")).toBeInTheDocument();
    expect(screen.getByText("Oldest processing: 2m 25s")).toBeInTheDocument();
    expect(screen.getByText("Reliability alerts: terminal_failures, pending_backlog, stalled_processing")).toBeInTheDocument();
    expect(screen.getByText("forbidden: 2")).toBeInTheDocument();
    expect(screen.getByText("rate_limited: 1")).toBeInTheDocument();
    expect(screen.getByText("retry_scheduled: 2")).toBeInTheDocument();
    expect(screen.getByLabelText("Enable reliability alerts")).toBeChecked();
    expect(screen.getByLabelText("Alert cooldown (seconds)")).toHaveValue(1800);
    expect(screen.getByLabelText("Alert cooldown (seconds)")).toHaveAttribute("step", "1");
    expect(screen.getByText("Alert reservation: not reserved")).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText("Enable reliability alerts"));
    // The API accepts every integer in range; the UI must not impose minute-only steps.
    fireEvent.change(screen.getByLabelText("Alert cooldown (seconds)"), { target: { value: "61" } });
    fireEvent.click(screen.getByRole("button", { name: "Save reliability alert settings" }));

    await waitFor(() => {
      const saveCall = fetchMock.mock.calls.find(([input, init]) =>
        String(input).endsWith("/audit/settings") && init?.method === "PUT"
      );
      expect(saveCall).toBeDefined();
      const body = JSON.parse(String(saveCall?.[1]?.body));
      expect(body).toEqual({
        enabled: true,
        reliability_alerts_enabled: false,
        reliability_cooldown_seconds: 61,
      });
      expect(body).not.toHaveProperty("log_channel_id");
      expect(body).not.toHaveProperty("retention_days");
    });
  });



  it("renders empty audit notification statistics without stale top-level counters", async () => {
    const emptyAuditData = {
      ...auditData,
      stats: {
        statuses: {}, failures: {}, attempts: {}, total: 0,
        failure_rate_percent: 0, pending_age_seconds: null,
        processing_age_seconds: null, alerts: [],
      },
      failed: [],
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse(auditCapabilities);
      if (url.endsWith("/audit/operations")) return jsonResponse(emptyAuditData);
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleLifecycle(null));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByText("Pending: 0")).toBeInTheDocument();
    expect(screen.getByText("Processing: 0")).toBeInTheDocument();
    expect(screen.getByText("Failed: 0")).toBeInTheDocument();
    expect(screen.getByText("Delivered: 0")).toBeInTheDocument();
    expect(screen.getByText("Total: 0")).toBeInTheDocument();
    expect(screen.getByText("Failure rate: 0%")).toBeInTheDocument();
    expect(screen.getByText("Oldest pending: none")).toBeInTheDocument();
    expect(screen.getByText("Oldest processing: none")).toBeInTheDocument();
    expect(screen.getByText("Reliability alerts: none")).toBeInTheDocument();
    expect(screen.queryByLabelText("Top failure categories")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Notification attempt outcomes")).not.toBeInTheDocument();
  });

  it("shows an active reservation age against its reclaim lease", async () => {
    const activeAuditData = {
      ...auditData,
      settings: {
        ...auditData.settings,
        reliability_reservation: { state: "active", age_seconds: 42, lease_seconds: 180 },
      },
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse(auditCapabilities);
      if (url.endsWith("/audit/operations")) return jsonResponse(activeAuditData);
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleLifecycle(null));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByText("Alert reservation: active · 42s / 180s lease")).toBeInTheDocument();
  });

  it("surfaces an expired reservation as reclaim eligible without offering a mutation", async () => {
    const expiredAuditData = {
      ...auditData,
      settings: {
        ...auditData.settings,
        reliability_reservation: { state: "expired — reclaim eligible", age_seconds: 240, lease_seconds: 180 },
      },
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse(auditCapabilities);
      if (url.endsWith("/audit/operations")) return jsonResponse(expiredAuditData);
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleLifecycle(null));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByText("Alert reservation: expired — reclaim eligible · 240s / 180s lease")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /reclaim/i })).not.toBeInTheDocument();
  });

  it("does not expose reliability-alert mutation controls without logs.manage", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL): Promise<Response> => {
      const url = String(input);
      if (url.endsWith("/dashboard-extensions")) return jsonResponse({ ...auditCapabilities, audit_manage: false });
      if (url.endsWith("/audit/operations")) return jsonResponse(auditData);
      if (url.includes("/community/tickets?")) return jsonResponse({ items: [], limit: 25, page: 1, status: "all", member_id: null, has_more: false });
      if (url.endsWith("/moderation/stats")) return jsonResponse({ rows: [] });
      if (url.endsWith("/dashboard-extensions/jobs")) return jsonResponse({ jobs: [] });
      if (url.endsWith("/roles/lifecycle")) return jsonResponse(roleLifecycle(null));
      if (url.endsWith("/roles/catalog")) return jsonResponse({ roles: [] });
      if (url.endsWith("/roles/channels")) return jsonResponse({ channels: [] });
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<DashboardExtensions guildId="100" />);
    fireEvent.click(screen.getByRole("button", { name: "Open extended controls" }));
    expect(await screen.findByLabelText("Audit notification operations")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save reliability alert settings" })).not.toBeInTheDocument();
  });
});
