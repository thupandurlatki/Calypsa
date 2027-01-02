import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "./App";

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

const profile = { user_id: "12345", username: "dashboard-user" };
const guild = { id: "10", name: "Managed Server", icon: null, is_owner: true, can_manage: true };
const security = {
  raid_enabled: false, raid_join_threshold: 8, raid_window_seconds: 10,
  anti_nuke_enabled: false, nuke_action_threshold: 3, nuke_window_seconds: 10,
  honeypot_channel_id: null, alert_channel_id: null
};
const automod = {
  enabled: false, spam_threshold: 5, spam_window_seconds: 8,
  mention_limit: 5, emoji_limit: 10, max_attachments: 5,
  block_links: false, block_invites: true
};
const workspace = (overrides: Record<string, unknown> = {}) => ({
  guild,
  configuration: { configured: true, enabled: true },
  can_manage_settings: true,
  can_view_audit: true,
  can_manage_automod: true,
  can_manage_rbac: true,
  roles: [
    { id: 50, name: "Moderator", priority: 50, is_system: true, permissions: ["moderation.warn"], member_count: 1, members: ["456"] }
  ],
  security,
  automod,
  automod_rules: [],
  audit: {
    events: [
      {
        id: 91, event_type: "member_banned", actor_id: "123", target_id: "456",
        details: { changes: { enabled: { before: false, after: true } } },
        created_at: "2026-12-20T12:00:00Z"
      }
    ],
    next_cursor: 90
  },
  ...overrides
});

describe("Calypsa dashboard", () => {
  it("provides a keyboard skip link to the main dashboard content", () => {
    render(<App />);
    const skipLink = screen.getByRole("link", { name: "Skip to main content" });
    expect(skipLink).toHaveAttribute("href", "#main-content");
    const target = document.getElementById("main-content");
    expect(target).toHaveAttribute("tabindex", "-1");
    expect(target).toHaveAttribute("aria-labelledby", "page-title");
  });


  it("announces the active guild selection and ignores stale workspace responses", async () => {
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const secondGuild = { ...guild, id: "20", name: "Second Server" };
    let resolveFirstWorkspace!: (response: Response) => void;
    const firstWorkspace = new Promise<Response>((resolve) => {
      resolveFirstWorkspace = resolve;
    });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild, secondGuild] }))
      .mockReturnValueOnce(firstWorkspace)
      .mockResolvedValueOnce(jsonResponse(workspace({ guild: secondGuild })));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);

    const firstButton = await screen.findByRole("button", { name: /managed server/i });
    const secondButton = screen.getByRole("button", { name: /second server/i });
    fireEvent.click(firstButton);

    expect(firstButton).toHaveAttribute("aria-busy", "true");
    expect(secondButton).toHaveAttribute("aria-busy", "false");

    fireEvent.click(secondButton);
    expect(firstButton).toHaveAttribute("aria-busy", "false");
    expect(secondButton).toHaveAttribute("aria-busy", "true");
    expect(await screen.findByRole("heading", { name: "Second Server" })).toBeInTheDocument();

    resolveFirstWorkspace(jsonResponse(workspace()));
    await waitFor(() => expect(secondButton).toHaveAttribute("aria-busy", "false"));
    expect(screen.getByRole("heading", { name: "Second Server" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Managed Server" })).not.toBeInTheDocument();
    expect(
      consoleError.mock.calls.some((args) => args.some(
        (value) => typeof value === "string" && value.includes("Encountered two children with the same key")
      ))
    ).toBe(false);
  });

  it("renders safe fallback labels for missing and invalid audit timestamps", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({
        audit: {
          events: [
            { id: 92, event_type: "invalid_timestamp", actor_id: null, target_id: null, details: {}, created_at: "not-a-date" },
            { id: 91, event_type: "missing_timestamp", actor_id: null, target_id: null, details: {}, created_at: null }
          ],
          next_cursor: null
        }
      })));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));

    const invalidEvent = await screen.findByText("invalid timestamp");
    const missingEvent = screen.getByText("missing timestamp");
    expect(invalidEvent.closest("li")?.querySelector("time")).toHaveTextContent("Unknown time");
    expect(invalidEvent.closest("li")?.querySelector("time")).not.toHaveAttribute("dateTime");
    expect(missingEvent.closest("li")?.querySelector("time")).toHaveTextContent("Unknown time");
    expect(missingEvent.closest("li")?.querySelector("time")).not.toHaveAttribute("dateTime");
    expect(screen.queryByText("Invalid Date")).not.toBeInTheDocument();
  });

  it("shows an accessible loading state while checking the session", () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => undefined)));
    render(<App />);
    expect(screen.getByRole("status")).toHaveTextContent("Checking your session and servers");
  });

  it("shows Discord sign-in when no session exists", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 401 })));
    render(<App />);
    expect(await screen.findByRole("link", { name: /continue with discord/i })).toHaveAttribute(
      "href", "/auth/discord/login"
    );
  });


  it.each([
    ["oauth_denied", "You cancelled Discord sign-in."],
    ["invalid_state", "This sign-in request could not be verified."],
    ["expired_state", "This sign-in request expired."],
    ["session_store_unavailable", "session storage is temporarily unavailable"],
    ["oauth_failed", "Discord sign-in could not be completed."]
  ])("shows a safe sign-in message for %s", async (errorCode, message) => {
    window.history.replaceState({}, "", "/?auth_error=" + errorCode);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 401 })));
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    window.history.replaceState({}, "", "/");
  });

  it("loads the aggregated workspace, paginates audit history, updates settings and signs out", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(jsonResponse({
        events: [
          { id: 91, event_type: "member_banned", actor_id: "123", target_id: "456", details: {}, created_at: "2026-12-20T12:00:00Z" },
          { id: 90, event_type: "role_updated", actor_id: "123", target_id: "789", details: {}, created_at: "2026-12-20T11:00:00Z" }
        ],
        next_cursor: 90
      }))
      .mockResolvedValueOnce(jsonResponse({ guild_id: "10", enabled: false, changed: true }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);

    expect(await screen.findByText("dashboard-user")).toBeInTheDocument();
    const server = await screen.findByRole("button", { name: /managed server/i });
    fireEvent.click(server);

    const overview = await screen.findByRole("region", { name: "Server overview" });
    expect(overview).toHaveTextContent("Managed Server");
    expect(overview).toHaveTextContent("Initialized");
    expect(overview).toHaveTextContent("Enabled");
    expect(await screen.findByText("member banned")).toBeInTheDocument();
    expect(screen.getByText("member banned").closest("ul")).toHaveAttribute("aria-live", "polite");
    expect(screen.getByText("member banned").closest("li")?.querySelector("time")).toHaveAttribute(
      "dateTime", "2026-12-20T12:00:00.000Z"
    );
    const details = screen.getByText("View redacted details");
    expect(details).toHaveAttribute("aria-label", "View redacted details for member banned event");
    const detailContent = screen.getByText((_, element) => element?.tagName === "PRE");
    expect(detailContent).not.toBeVisible();
    fireEvent.click(details);
    expect(detailContent).toBeVisible();
    expect(detailContent).toHaveTextContent('"before": false');
    expect(detailContent).toHaveTextContent('"after": true');
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true, value: { writeText }
    });
    fireEvent.click(screen.getByRole("button", { name: "Copy redacted details for audit event 91" }));
    expect(await screen.findByRole("button", { name: "Copy redacted details for audit event 91" })).toHaveTextContent("Copied");
    expect(screen.getByRole("button", { name: "Copy redacted details for audit event 91" })).toHaveAttribute("aria-live", "polite");
    expect(writeText).toHaveBeenCalledWith(JSON.stringify(
      { changes: { enabled: { before: false, after: true } } }, null, 2
    ));
    expect(screen.getByRole("checkbox", { name: "Enable raid protection" })).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Enable AutoMod" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "RBAC roles" })).toHaveTextContent("Moderator");
    expect(screen.getByRole("region", { name: "RBAC roles" })).toHaveTextContent("moderation.warn");
    expect(fetchMock).toHaveBeenNthCalledWith(3, "/api/v1/guilds/10/workspace", {
      credentials: "same-origin"
    });

    fireEvent.click(screen.getByRole("button", { name: "Load more audit events" }));
    expect(await screen.findByText("role updated")).toBeInTheDocument();
    expect(screen.getAllByText("member banned")).toHaveLength(1);
    expect(screen.getByRole("list", { name: "Audit events" }).querySelectorAll("li")).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Load more audit events" })).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenNthCalledWith(4, "/api/v1/guilds/10/audit?limit=10&before_id=90", {
      credentials: "same-origin"
    });

    fireEvent.click(screen.getByRole("button", { name: "Disable Calypsa" }));
    await waitFor(() => expect(overview).toHaveTextContent("Disabled"));
    expect(fetchMock).toHaveBeenNthCalledWith(5, "/api/v1/guilds/10/settings", {
      method: "PATCH",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: false })
    });

    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(screen.getByRole("link", { name: /continue with discord/i })).toBeInTheDocument());
    expect(fetchMock).toHaveBeenLastCalledWith("/auth/logout", {
      method: "POST", credentials: "same-origin"
    });
  });

  it.each([-1, 1.5, Number.MAX_SAFE_INTEGER + 1])(
    "does not offer audit pagination for invalid initial cursor %s",
    async (invalidCursor) => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse(profile))
        .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
        .mockResolvedValueOnce(jsonResponse(workspace({
          audit: { events: [], next_cursor: invalidCursor }
        })));
      vi.stubGlobal("fetch", fetchMock);
      render(<App />);
      fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
      await screen.findByRole("region", { name: "Server overview" });
      expect(screen.queryByRole("button", { name: "Load more audit events" })).not.toBeInTheDocument();
    }
  );

  it.each([-1, 95, 1.5])(
    "stops audit pagination when an appended cursor is invalid or does not advance (%s)",
    async (nextCursor) => {
      const fetchMock = vi.fn()
        .mockResolvedValueOnce(jsonResponse(profile))
        .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
        .mockResolvedValueOnce(jsonResponse(workspace()))
        .mockResolvedValueOnce(jsonResponse({
          events: [
            { id: 90, event_type: "role_updated", actor_id: "123", target_id: "789", details: {}, created_at: "2026-12-20T11:00:00Z" }
          ],
          next_cursor: nextCursor
        }));
      vi.stubGlobal("fetch", fetchMock);
      render(<App />);
      fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
      expect(await screen.findByText("member banned")).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: "Load more audit events" }));
      expect(await screen.findByText("role updated")).toBeInTheDocument();
      expect(screen.getByRole("list", { name: "Audit events" }).querySelectorAll("li")).toHaveLength(2);
      expect(screen.queryByRole("button", { name: "Load more audit events" })).not.toBeInTheDocument();
    }
  );

  it("initializes an unconfigured server from the Dashboard and enables Calypsa", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({
        configuration: { configured: false, enabled: null },
        can_view_audit: false,
        audit: null
      })))
      .mockResolvedValueOnce(jsonResponse({ guild_id: "10", enabled: true, changed: true }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const overview = await screen.findByRole("region", { name: "Server overview" });
    expect(overview).toHaveTextContent("Not initialized");
    expect(overview).toHaveTextContent("Awaiting setup");
    expect(screen.getByText(/initialize this server to create its settings record/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Initialize Calypsa" }));
    await waitFor(() => expect(overview).toHaveTextContent("Initialized"));
    expect(overview).toHaveTextContent("Enabled");
    expect(fetchMock).toHaveBeenNthCalledWith(4, "/api/v1/guilds/10/settings", {
      method: "PATCH",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled: true })
    });
    expect(screen.getByRole("button", { name: "Disable Calypsa" })).toBeInTheDocument();
  });

  it("keeps a server uninitialized when first-run setup fails", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({
        configuration: { configured: false, enabled: null },
        can_view_audit: false,
        audit: null
      })))
      .mockResolvedValueOnce(new Response(null, { status: 503 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);

    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const overview = await screen.findByRole("region", { name: "Server overview" });
    fireEvent.click(screen.getByRole("button", { name: "Initialize Calypsa" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The server setting could not be updated.");
    expect(overview).toHaveTextContent("Not initialized");
    expect(overview).toHaveTextContent("Awaiting setup");
    expect(screen.getByRole("button", { name: "Initialize Calypsa" })).toBeInTheDocument();
  });

  it("renders Discord server icons with decorative alternative text", async () => {
    const guildWithIcon = { ...guild, icon: "abc123hash" };
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guildWithIcon] })));
    const { container } = render(<App />);

    await screen.findByRole("button", { name: /managed server/i });
    const icon = container.querySelector("img.guild-avatar-image");
    expect(icon).toHaveAttribute(
      "src",
      "https://cdn.discordapp.com/icons/10/abc123hash.png?size=96"
    );
    expect(icon).toHaveAttribute("alt", "");
    expect(icon).toHaveAttribute("loading", "lazy");
  });

  it("falls back to the server initial when its Discord icon fails to load", async () => {
    const guildWithIcon = { ...guild, icon: "missing-icon" };
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guildWithIcon] })));
    const { container } = render(<App />);
    const card = await screen.findByRole("button", { name: /managed server/i });
    const icon = card.querySelector("img.guild-avatar-image");
    expect(icon).not.toBeNull();
    fireEvent.error(icon as HTMLImageElement);
    expect(await screen.findByText("M")).toHaveAttribute("aria-hidden", "true");
    expect(container.querySelector("img.guild-avatar-image")).toBeNull();
  });

  it("filters managed servers locally and announces when no servers match", async () => {
    const secondGuild = { ...guild, id: "20", name: "Second Server" };
    const accentedGuild = { ...guild, id: "30", name: "Élite Guild" };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild, secondGuild, accentedGuild] }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);

    const search = await screen.findByRole("searchbox", { name: "Search managed servers" });
    expect(screen.getByRole("button", { name: /managed server/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /second server/i })).toBeInTheDocument();

    fireEvent.change(search, { target: { value: "SECOND" } });
    expect(screen.queryByRole("button", { name: /managed server/i })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /second server/i })).toBeInTheDocument();

    fireEvent.change(search, { target: { value: "elite" } });
    expect(screen.getByRole("button", { name: /élite guild/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /managed server/i })).not.toBeInTheDocument();

    fireEvent.change(search, { target: { value: "30" } });
    expect(screen.getByRole("button", { name: /élite guild/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /second server/i })).not.toBeInTheDocument();

    fireEvent.change(search, { target: { value: "not present" } });
    expect(await screen.findByRole("status")).toHaveTextContent(
      "No managed servers match “not present”. Clear the search to see all servers."
    );

    fireEvent.change(search, { target: { value: "" } });
    expect(screen.getByRole("button", { name: /managed server/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /second server/i })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("copies the selected Discord server ID and announces completion", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true, value: { writeText }
    });
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace())));
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const copyButton = await screen.findByRole("button", { name: "Copy server ID" });
    expect(screen.getByText("Discord ID · 10")).toBeInTheDocument();
    fireEvent.click(copyButton);
    expect(await screen.findByRole("button", { name: "Copied" })).toHaveAttribute("aria-live", "polite");
    expect(writeText).toHaveBeenCalledWith("10");
  });

  it("refreshes the managed server list and reloads the selected workspace", async () => {
    const secondGuild = { ...guild, id: "20", name: "Second Server" };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild, secondGuild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({
        configuration: { configured: true, enabled: false }
      })));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const refreshButton = await screen.findByRole("button", { name: "Refresh servers" });
    fireEvent.click(refreshButton);

    expect(await screen.findByRole("button", { name: /second server/i })).toBeInTheDocument();
    await waitFor(() => expect(fetchMock).toHaveBeenNthCalledWith(5, "/api/v1/guilds/10/workspace", {
      credentials: "same-origin"
    }));
    expect(screen.getByRole("heading", { name: "Managed Server" })).toBeInTheDocument();
    expect(screen.getByText("Disabled")).toBeInTheDocument();
    expect(refreshButton).toHaveTextContent("Refresh servers");
    expect(screen.getByRole("region", { name: "Servers you manage" })).toHaveAttribute("aria-busy", "false");
  });

  it("keeps a newer server selection when a refresh started for the previous server resolves", async () => {
    const secondGuild = { ...guild, id: "20", name: "Second Server" };
    let resolveRefresh!: (response: Response) => void;
    const pendingRefresh = new Promise<Response>((resolve) => {
      resolveRefresh = resolve;
    });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild, secondGuild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockReturnValueOnce(pendingRefresh)
      .mockResolvedValueOnce(jsonResponse(workspace({ guild: secondGuild })));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const refreshButton = await screen.findByRole("button", { name: "Refresh servers" });
    fireEvent.click(refreshButton);
    fireEvent.click(await screen.findByRole("button", { name: /second server/i }));

    expect(await screen.findByRole("heading", { name: "Second Server" })).toBeInTheDocument();
    resolveRefresh(jsonResponse({ guilds: [guild, secondGuild] }));

    await waitFor(() => expect(refreshButton).toBeEnabled());
    expect(screen.getByRole("heading", { name: "Second Server" })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(5);
  });

  it("clears a selected workspace when a refresh revokes server access", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(jsonResponse({ guilds: [] }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    fireEvent.click(await screen.findByRole("button", { name: "Refresh servers" }));

    expect(await screen.findByText(/no servers with manage server or administrator access/i)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Server overview" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Managed Server" })).not.toBeInTheDocument();
  });

  it("prevents duplicate server-list refresh requests while one is in flight", async () => {
    let resolveRefresh!: (response: Response) => void;
    const pendingRefresh = new Promise<Response>((resolve) => {
      resolveRefresh = resolve;
    });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockReturnValueOnce(pendingRefresh);
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    const refreshButton = await screen.findByRole("button", { name: "Refresh servers" });
    const guildRegion = screen.getByRole("region", { name: "Servers you manage" });

    fireEvent.click(refreshButton);
    expect(refreshButton).toBeDisabled();
    expect(guildRegion).toHaveAttribute("aria-busy", "true");
    fireEvent.click(refreshButton);
    expect(fetchMock).toHaveBeenCalledTimes(3);

    resolveRefresh(jsonResponse({ guilds: [guild] }));
    await waitFor(() => expect(refreshButton).toBeEnabled());
    expect(guildRegion).toHaveAttribute("aria-busy", "false");
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("returns to sign-in when refreshing detects an expired dashboard session", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(new Response(null, { status: 401 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    fireEvent.click(await screen.findByRole("button", { name: "Refresh servers" }));

    expect(await screen.findByText("Connect your Discord account")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /managed server/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("preserves the current server list when a refresh request fails", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse({ message: "unavailable" }, 503));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    const serverButton = await screen.findByRole("button", { name: /managed server/i });
    fireEvent.click(await screen.findByRole("button", { name: "Refresh servers" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Your server list is temporarily unavailable.");
    expect(serverButton).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Refresh servers" })).toBeEnabled();
  });

  it("shows an empty state when the user has no manageable servers", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [] })));
    render(<App />);
    const emptyState = await screen.findByText(/no servers with manage server or administrator access/i);
    expect(emptyState).toHaveAttribute("role", "status");
  });

  it("announces an empty managed-role list as a status update", async () => {
    const emptyRoles = workspace({ roles: [] });
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(emptyRoles)));
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const emptyState = await screen.findByText("No managed roles have been configured for this server.");
    expect(emptyState).toHaveAttribute("role", "status");
  });

  it("shows a safe error when session lookup fails", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("network unavailable")));
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent("network unavailable");
  });

  it("hides privileged controls when the workspace denies RBAC capabilities", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({
        can_manage_settings: false,
        can_manage_automod: false,
        can_manage_rbac: false,
        can_view_audit: false,
        security: null,
        automod: null,
        audit: null
      }))));
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    expect(await screen.findByRole("region", { name: "Server overview" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Disable Calypsa" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Security settings" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "AutoMod settings" })).not.toBeInTheDocument();
    expect(screen.getByText(/requires the security.manage permission/i)).toBeInTheDocument();
  });

  it("does not optimistically change availability when the save request fails", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({
        can_manage_automod: false,
        can_view_audit: false,
        automod: null,
        audit: null
      })))
      .mockResolvedValueOnce(new Response(null, { status: 503 })));
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const overview = await screen.findByRole("region", { name: "Server overview" });
    fireEvent.click(await screen.findByRole("button", { name: "Disable Calypsa" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The server setting could not be updated.");
    expect(overview).toHaveTextContent("Enabled");
    expect(screen.getByRole("button", { name: "Disable Calypsa" })).toBeInTheDocument();
  });

  it("shows a safe message when the workspace cannot be loaded", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(new Response(null, { status: 503 })));
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Server workspace is temporarily unavailable.");
  });

  it("ignores a late workspace response after another server is selected", async () => {
    let resolveFirst!: (response: Response) => void;
    const firstWorkspace = new Promise<Response>((resolve) => { resolveFirst = resolve; });
    const secondGuild = { ...guild, id: "20", name: "Second Server" };
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/v1/me") return Promise.resolve(jsonResponse(profile));
      if (url === "/api/v1/guilds") return Promise.resolve(jsonResponse({ guilds: [guild, secondGuild] }));
      if (url === "/api/v1/guilds/10/workspace") return firstWorkspace;
      if (url === "/api/v1/guilds/20/workspace") {
        return Promise.resolve(jsonResponse(workspace({
          guild: secondGuild, can_manage_settings: false, can_manage_automod: false,
          can_view_audit: false, security: null, automod: null, audit: null
        })));
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    fireEvent.click(await screen.findByRole("button", { name: /second server/i }));
    const overview = await screen.findByRole("region", { name: "Server overview" });
    expect(overview).toHaveTextContent("Second Server");
    resolveFirst(jsonResponse(workspace({ guild })));
    await waitFor(() => expect(overview).toHaveTextContent("Second Server"));
    expect(overview).not.toHaveTextContent("Managed Server");
  });

  it("announces security settings while a save is in progress", async () => {
    let resolveSave!: (response: Response) => void;
    const pendingSave = new Promise<Response>((resolve) => {
      resolveSave = resolve;
    });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({
        can_view_audit: false, can_manage_automod: false, automod: null, audit: null
      })))
      .mockReturnValueOnce(pendingSave);
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const panel = await screen.findByRole("region", { name: "Security settings" });
    expect(panel).toHaveAttribute("aria-busy", "false");

    fireEvent.click(screen.getByRole("button", { name: "Save security settings" }));
    expect(panel).toHaveAttribute("aria-busy", "true");
    resolveSave(jsonResponse({ settings: security, changed: true }));
    await waitFor(() => expect(panel).toHaveAttribute("aria-busy", "false"));
  });

  it("loads and saves RBAC-protected security settings", async () => {
    const initial = { ...security };
    const updated = { ...initial, raid_enabled: true, raid_join_threshold: 12 };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({
        can_view_audit: false, can_manage_automod: false, automod: null, audit: null,
        security: initial
      })))
      .mockResolvedValueOnce(jsonResponse({ settings: updated, changed: true }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const raid = await screen.findByRole("checkbox", { name: "Enable raid protection" });
    fireEvent.click(raid);
    fireEvent.change(screen.getByLabelText("Raid join threshold"), { target: { value: "12" } });
    fireEvent.click(screen.getByRole("button", { name: "Save security settings" }));
    await waitFor(() => expect(fetchMock).toHaveBeenNthCalledWith(4, "/api/v1/guilds/10/security", {
      method: "PATCH",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(updated)
    }));
    await waitFor(() => expect(screen.getByRole("checkbox", { name: "Enable raid protection" })).toBeChecked());
  });

  it("loads and saves AutoMod settings only for users with automod.manage", async () => {
    const initial = { ...automod };
    const updated = { ...initial, enabled: true, spam_threshold: 7 };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({
        can_manage_settings: false, can_view_audit: false, can_manage_automod: true,
        security: null, audit: null, automod: initial
      })))
      .mockResolvedValueOnce(jsonResponse({ settings: updated, changed: true }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const enabled = await screen.findByRole("checkbox", { name: "Enable AutoMod" });
    fireEvent.click(enabled);
    fireEvent.change(screen.getByLabelText("Spam threshold"), { target: { value: "7" } });
    fireEvent.click(screen.getByRole("button", { name: "Save AutoMod settings" }));
    await waitFor(() => expect(fetchMock).toHaveBeenNthCalledWith(4, "/api/v1/guilds/10/automod", {
      method: "PATCH",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(updated)
    }));
    await waitFor(() => expect(screen.getByRole("checkbox", { name: "Enable AutoMod" })).toBeChecked());
  });
});


  it("creates roles and grants, revokes and deletes permissions through RBAC APIs", async () => {
    vi.stubGlobal("confirm", vi.fn(() => true));
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({
        can_manage_settings: false, can_view_audit: false, can_manage_automod: false,
        security: null, automod: null, audit: null, roles: [], permission_catalog: ["community.suggest", "moderation.warn"]
      })))
      .mockResolvedValueOnce(jsonResponse({ id: 51, name: "Helper", priority: 10, is_system: false }, 201))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(jsonResponse({ guild_id: "10", role_id: 51, permission: "community.suggest", enabled: true }))
      .mockResolvedValueOnce(jsonResponse({ guild_id: "10", role_id: 51, permission: "community.suggest", enabled: false }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    fireEvent.change(await screen.findByLabelText("New role name"), { target: { value: "Helper" } });
    fireEvent.change(screen.getByLabelText("New role priority"), { target: { value: "10" } });
    fireEvent.click(screen.getByRole("button", { name: "Create role" }));
    expect(await screen.findByText("Helper")).toBeInTheDocument();
    expect(await screen.findByText(/2 available of 2 registered permissions/)).toBeInTheDocument();
    expect(screen.getByText(/Full catalog: \/permission-catalog or ;permission-catalog/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Discord member ID to add to Helper"), { target: { value: "456" } });
    fireEvent.click(screen.getByRole("button", { name: "Assign Helper to member" }));
    expect(await screen.findByText("456")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenNthCalledWith(5, "/api/v1/guilds/10/rbac/roles/51/members/456", {
      method: "POST", credentials: "same-origin"
    });

    fireEvent.change(screen.getByLabelText("Permission to add to Helper"), { target: { value: "community.suggest" } });
    await waitFor(() => expect(screen.getByRole("button", { name: "Add permission to Helper" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Add permission to Helper" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(6));
    expect(fetchMock).toHaveBeenNthCalledWith(6, "/api/v1/guilds/10/rbac/roles/51/permissions", {
      method: "PATCH",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ permission: "community.suggest", enabled: true })
    });
    expect(await screen.findByText("community.suggest")).toBeInTheDocument();
    expect(await screen.findByText(/1 available of 2 registered permissions/)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenNthCalledWith(6, "/api/v1/guilds/10/rbac/roles/51/permissions", {
      method: "PATCH",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ permission: "community.suggest", enabled: true })
    });

    await waitFor(() => expect(screen.getByRole("button", { name: "Remove community.suggest from Helper" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Remove community.suggest from Helper" }));
    await waitFor(() => expect(screen.queryByRole("button", {
      name: "Remove community.suggest from Helper"
    })).not.toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole("button", { name: "Remove Helper from member 456" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Remove Helper from member 456" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Remove Helper from member 456" })).not.toBeInTheDocument());
    expect(fetchMock).toHaveBeenNthCalledWith(8, "/api/v1/guilds/10/rbac/roles/51/members/456", {
      method: "DELETE", credentials: "same-origin"
    });

    await waitFor(() => expect(screen.getByRole("button", { name: "Delete Helper role" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Delete Helper role" }));
    await waitFor(() => expect(screen.queryByText("Helper")).not.toBeInTheDocument());
    expect(fetchMock).toHaveBeenNthCalledWith(9, "/api/v1/guilds/10/rbac/roles/51", {
      method: "DELETE", credentials: "same-origin"
    });
  });


  it("filters audit history by event type and actor", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(jsonResponse({
        events: [
          { id: 92, event_type: "member_banned", actor_id: "123", target_id: "456", details: {}, created_at: "2026-12-20T12:00:00Z" }
        ],
        next_cursor: 91
      }))
      .mockResolvedValueOnce(jsonResponse({
        events: [
          { id: 90, event_type: "member_banned", actor_id: "123", target_id: "457", details: {}, created_at: "2026-12-20T11:00:00Z" }
        ],
        next_cursor: null
      }))
      .mockResolvedValueOnce(jsonResponse({
        events: [
          { id: 93, event_type: "role_created", actor_id: "123", target_id: "50", details: {}, created_at: "2026-12-20T10:00:00Z" }
        ],
        next_cursor: null
      }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    await screen.findByText("member banned");
    await waitFor(() => expect(screen.getByRole("region", { name: "Audit history" })).toHaveAttribute("aria-busy", "false"));
    fireEvent.change(screen.getByLabelText("Filter by event type"), { target: { value: "member_banned" } });
    expect(screen.getByLabelText("Filter by event type")).toHaveAttribute("type", "search");
    fireEvent.change(screen.getByLabelText("Filter by actor ID"), { target: { value: "123" } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Filter by actor ID")).toHaveAttribute("aria-invalid", "false");
    fireEvent.change(screen.getByLabelText("Filter by target ID"), { target: { value: "456" } });
    fireEvent.change(screen.getByLabelText("Filter from date"), { target: { value: "2026-12-20T12:00" } });
    fireEvent.change(screen.getByLabelText("Filter to date"), { target: { value: "2026-12-20T14:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
    expect(await screen.findByText("member banned")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Filter by actor ID"), { target: { value: "789" } });
    const from = new Date("2026-12-20T12:00").toISOString();
    const to = new Date("2026-12-20T14:00").toISOString();
    const filterQuery = new URLSearchParams({
      event_type: "member_banned", actor_id: "789", target_id: "456", from, to
    }).toString();
    expect(screen.getByRole("link", { name: "Export CSV" })).toHaveAttribute(
      "href", `/api/v1/guilds/10/audit/export?${filterQuery}`
    );
    const pageQuery = new URLSearchParams({
      limit: "10", event_type: "member_banned", actor_id: "123", target_id: "456", from, to
    }).toString();
    expect(fetchMock).toHaveBeenNthCalledWith(4, `/api/v1/guilds/10/audit?${pageQuery}`, {
      credentials: "same-origin"
    });
    fireEvent.click(screen.getByRole("button", { name: "Load more audit events" }));
    expect(await screen.findByText("Actor 123 · Target 457")).toBeInTheDocument();
    const nextPageQuery = new URLSearchParams({
      limit: "10", before_id: "91", event_type: "member_banned", actor_id: "123", target_id: "456", from, to
    }).toString();
    expect(fetchMock).toHaveBeenNthCalledWith(5, `/api/v1/guilds/10/audit?${nextPageQuery}`, {
      credentials: "same-origin"
    });
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(await screen.findByText("role created")).toBeInTheDocument();
    expect(screen.getByLabelText("Filter by event type")).toHaveValue("");
    expect(screen.getByLabelText("Filter by actor ID")).toHaveValue("");
    expect(screen.getByLabelText("Filter by target ID")).toHaveValue("");
    expect(screen.getByLabelText("Filter from date")).toHaveValue("");
    expect(screen.getByLabelText("Filter to date")).toHaveValue("");
    expect(screen.getByRole("link", { name: "Export CSV" })).toHaveAttribute(
      "href", "/api/v1/guilds/10/audit/export?"
    );
    expect(fetchMock).toHaveBeenNthCalledWith(6, "/api/v1/guilds/10/audit?limit=10", {
      credentials: "same-origin"
    });
  });


  it("rejects reversed audit date ranges before issuing a request", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    fireEvent.change(await screen.findByLabelText("Filter from date"), {
      target: { value: "2026-12-21T12:00" }
    });
    fireEvent.change(screen.getByLabelText("Filter to date"), {
      target: { value: "2026-12-20T12:00" }
    });
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The audit date range is invalid.");
    expect(screen.getByLabelText("Filter to date")).toHaveFocus();
    expect(screen.getByLabelText("Filter from date")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Filter to date")).toHaveAttribute("aria-describedby", "audit-filter-error");
    fireEvent.change(screen.getByLabelText("Filter to date"), { target: { value: "2026-12-22T12:00" } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Filter from date")).toHaveAttribute("aria-invalid", "false");
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });


  it("validates actor and target snowflakes before audit requests or exports", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    fireEvent.change(await screen.findByLabelText("Filter by actor ID"), { target: { value: "not-a-number" } });
    expect(screen.getByRole("link", { name: "Export CSV" })).toHaveAttribute("aria-disabled", "true");
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Actor ID must be a valid Discord snowflake.");
    expect(screen.getByLabelText("Filter by actor ID")).toHaveFocus();
    expect(screen.getByLabelText("Filter by actor ID")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Filter by actor ID")).toHaveAttribute("aria-describedby", "audit-filter-error");
    fireEvent.change(screen.getByLabelText("Filter by event type"), { target: { value: "member_banned" } });
    expect(await screen.findByRole("alert")).toHaveTextContent("Actor ID must be a valid Discord snowflake.");
    expect(screen.getByLabelText("Filter by actor ID")).toHaveAttribute("aria-invalid", "true");
    expect(fetchMock).toHaveBeenCalledTimes(3);

    fireEvent.change(screen.getByLabelText("Filter by actor ID"), { target: { value: "123" } });
    fireEvent.change(screen.getByLabelText("Filter by target ID"), { target: { value: "0" } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Target ID must be a valid Discord snowflake.");
    expect(screen.getByLabelText("Filter by target ID")).toHaveFocus();
    expect(screen.getByLabelText("Filter by target ID")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Filter by target ID")).toHaveAttribute("aria-describedby", "audit-filter-error");
    fireEvent.change(screen.getByLabelText("Filter by target ID"), { target: { value: "456" } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Filter by target ID")).toHaveAttribute("aria-invalid", "false");
    expect(screen.getByLabelText("Filter by target ID")).not.toHaveAttribute("aria-describedby");
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });


  it("announces an empty audit history result", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({ audit: { events: [], next_cursor: null } })));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const emptyMessage = await screen.findByText("No audit events are available for this server.");
    expect(emptyMessage).toHaveAttribute("role", "status");
    expect(screen.getByRole("list", { name: "Audit events" })).toHaveAttribute("id", "audit-event-list");
    expect(screen.getByRole("form", { name: "Audit history filters" })).toHaveAttribute("aria-controls", "audit-event-list");
  });

  it("marks audit history busy during an in-flight refresh", async () => {
    let resolveRefresh!: (response: Response) => void;
    const pendingRefresh = new Promise<Response>((resolve) => { resolveRefresh = resolve; });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockReturnValueOnce(pendingRefresh);
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const auditPanel = await screen.findByRole("region", { name: "Audit history" });
    await waitFor(() => expect(auditPanel).toHaveAttribute("aria-busy", "false"));

    const eventTypeFilter = screen.getByLabelText("Filter by event type");
    fireEvent.click(screen.getByRole("button", { name: "Refresh audit history" }));
    expect(auditPanel).toHaveAttribute("aria-busy", "true");
    expect(eventTypeFilter).toBeDisabled();
    resolveRefresh(jsonResponse({ events: [], next_cursor: null }));
    await waitFor(() => expect(auditPanel).toHaveAttribute("aria-busy", "false"));
    expect(eventTypeFilter).toBeEnabled();
  });

  it("refreshes the first audit page while preserving active filters", async () => {
    const initialEvent = {
      id: 92, event_type: "member_banned", actor_id: "123", target_id: "456",
      details: {}, created_at: "2026-12-20T12:00:00Z"
    };
    const refreshedEvent = {
      id: 95, event_type: "member_banned", actor_id: "123", target_id: "456",
      details: {}, created_at: "2026-12-20T12:05:00Z"
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({ audit: { events: [initialEvent], next_cursor: 91 } })))
      .mockResolvedValueOnce(jsonResponse({ events: [refreshedEvent], next_cursor: 94 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    expect(await screen.findByText("member banned")).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Audit history" })).toHaveAttribute("aria-busy", "false");
    fireEvent.change(screen.getByLabelText("Filter by event type"), { target: { value: "member_banned" } });
    fireEvent.change(screen.getByLabelText("Filter by actor ID"), { target: { value: "123" } });
    fireEvent.click(screen.getByRole("button", { name: "Refresh audit history" }));
    await waitFor(() => expect(fetchMock).toHaveBeenNthCalledWith(4,
      "/api/v1/guilds/10/audit?limit=10&event_type=member_banned&actor_id=123",
      { credentials: "same-origin" }
    ));
    expect(await screen.findByText("Actor 123 · Target 456")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Load more audit events" })).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Audit events" })).toHaveAttribute("id", "audit-event-list");
    expect(screen.getByRole("button", { name: "Load more audit events" })).toHaveAttribute("aria-controls", "audit-event-list");
  });


  it("disables audit CSV export for reversed date ranges without crashing", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    fireEvent.change(await screen.findByLabelText("Filter from date"), {
      target: { value: "2026-12-21T12:00" }
    });
    fireEvent.change(screen.getByLabelText("Filter to date"), {
      target: { value: "2026-12-20T12:00" }
    });
    const exportLink = screen.getByRole("link", { name: "Export CSV" });
    expect(exportLink).toHaveAttribute("aria-disabled", "true");
    expect(exportLink).toHaveAttribute("href", "#");
    expect(exportLink).toHaveAttribute("tabindex", "-1");
    fireEvent.click(exportLink);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });


  it("treats malformed audit events in the workspace response as an empty history", async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse(profile))
    .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
    .mockResolvedValueOnce(jsonResponse(workspace({
      audit: { events: { unexpected: true } as never, next_cursor: null }
    })));
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
  expect(await screen.findByText("No audit events are available for this server.")).toBeInTheDocument();
});

it.each(["filter", "clear"])(
  "treats malformed audit events returned by %s as an empty history",
  async action => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(jsonResponse({ events: { unexpected: true }, next_cursor: null }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    expect(await screen.findByText("No audit events are available for this server.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: action === "filter" ? "Apply filters" : "Clear filters" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
    expect(screen.getByText("No audit events are available for this server.")).toBeInTheDocument();
  }
);

it("uses an unfiltered cursor after clearing audit filters", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(jsonResponse({
        events: [
          { id: 92, event_type: "member_banned", actor_id: "123", target_id: "456", details: {}, created_at: "2026-12-20T12:00:00Z" }
        ],
        next_cursor: 91
      }))
      .mockResolvedValueOnce(jsonResponse({
        events: [
          { id: 90, event_type: "role_created", actor_id: "123", target_id: "50", details: {}, created_at: "2026-12-20T11:00:00Z" }
        ],
        next_cursor: 89
      }))
      .mockResolvedValueOnce(jsonResponse({ events: [], next_cursor: null }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    await screen.findByText("member banned");
    await waitFor(() => expect(screen.getByRole("region", { name: "Audit history" })).toHaveAttribute("aria-busy", "false"));
    fireEvent.change(screen.getByLabelText("Filter by event type"), { target: { value: "member_banned" } });
    fireEvent.change(screen.getByLabelText("Filter by actor ID"), { target: { value: "123" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
    expect(await screen.findByText("member banned")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(await screen.findByText("role created")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Load more audit events" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(6));
    expect(fetchMock).toHaveBeenNthCalledWith(6, "/api/v1/guilds/10/audit?limit=10&before_id=89", {
      credentials: "same-origin"
    });
  });

  it("clears a request-level audit error when a filter draft is edited", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(jsonResponse({ message: "temporarily unavailable" }, 503));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    await waitFor(() => expect(screen.getByRole("region", { name: "Audit history" })).toHaveAttribute("aria-busy", "false"));
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Audit filters could not be applied.");
    fireEvent.change(screen.getByLabelText("Filter by event type"), { target: { value: "role_updated" } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("form", { name: "Audit history filters" })).not.toHaveAttribute("aria-describedby");
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it("keeps the previous applied pagination filters when applying new filters fails", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(jsonResponse({ message: "temporarily unavailable" }, 503))
      .mockResolvedValueOnce(jsonResponse({ events: [], next_cursor: null }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    expect(await screen.findByText("member banned")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("region", { name: "Audit history" })).toHaveAttribute("aria-busy", "false"));
    fireEvent.change(screen.getByLabelText("Filter by event type"), { target: { value: "role_updated" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Audit filters could not be applied.");
    expect(screen.getByLabelText("Filter by event type")).toHaveValue("role_updated");
    expect(screen.getByText("member banned")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Load more audit events" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(5));
    expect(fetchMock).toHaveBeenNthCalledWith(5, "/api/v1/guilds/10/audit?limit=10&before_id=90", {
      credentials: "same-origin"
    });
  });

  it("preserves audit filter drafts when clearing filters fails", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(jsonResponse({ message: "temporarily unavailable" }, 503));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    expect(await screen.findByText("member banned")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("region", { name: "Audit history" })).toHaveAttribute("aria-busy", "false"));
    fireEvent.change(screen.getByLabelText("Filter by event type"), { target: { value: "member_banned" } });
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Audit filters could not be cleared.");
    expect(screen.getByLabelText("Filter by event type")).toHaveValue("member_banned");
    expect(screen.getByText("member banned")).toBeInTheDocument();
  });

  it("prevents duplicate audit filter requests while a request is in flight", async () => {
    let resolveFilters!: (response: Response) => void;
    const filterResponse = new Promise<Response>((resolve) => { resolveFilters = resolve; });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockReturnValueOnce(filterResponse);
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const eventType = await screen.findByLabelText("Filter by event type");
    fireEvent.change(eventType, { target: { value: "member_banned" } });
    const form = eventType.closest("form");
    expect(form).not.toBeNull();
    fireEvent.submit(form!);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
    fireEvent.submit(form!);
    expect(fetchMock).toHaveBeenCalledTimes(4);
    resolveFilters(jsonResponse({ events: [], next_cursor: null }));
    await waitFor(() => expect(screen.getByRole("region", { name: "Audit history" })).toHaveAttribute("aria-busy", "false"));
  });

  it.each([90, 95])("stops audit pagination when the server does not advance the cursor (%i)", async (nextCursor) => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(jsonResponse({ events: [], next_cursor: nextCursor }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const loadMore = await screen.findByRole("button", { name: "Load more audit events" });
    fireEvent.click(loadMore);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Load more audit events" })).not.toBeInTheDocument());
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it("keeps existing audit events visible when loading another page fails", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(jsonResponse({ message: "temporarily unavailable" }, 503))
      .mockResolvedValueOnce(jsonResponse({
        events: [
          { id: 91, event_type: "member_banned", actor_id: "123", target_id: "456", details: {}, created_at: "2026-12-20T12:00:00Z" }
        ],
        next_cursor: 89
      }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    expect(await screen.findByText("member banned")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Load more audit events" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("More audit history is temporarily unavailable.");
    expect(screen.getByText("member banned")).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Audit events" })).toBeInTheDocument();
    expect(screen.getByRole("form", { name: "Audit history filters" })).toHaveAttribute("aria-describedby", "audit-filter-error");
    expect(screen.getByRole("button", { name: "Load more audit events" })).toHaveAttribute("aria-describedby", "audit-filter-error");
    fireEvent.click(screen.getByRole("button", { name: "Refresh audit history" }));
    await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
    expect(screen.getByRole("form", { name: "Audit history filters" })).not.toHaveAttribute("aria-describedby");
    expect(screen.getByRole("button", { name: "Load more audit events" })).not.toHaveAttribute("aria-describedby");
  });

  it("announces when another audit page is loading", async () => {
    let resolvePage!: (response: Response) => void;
    const pageResponse = new Promise<Response>((resolve) => { resolvePage = resolve; });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockReturnValueOnce(pageResponse);
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    fireEvent.click(await screen.findByRole("button", { name: "Load more audit events" }));
    const loadingButton = await screen.findByRole("button", { name: "Loading more audit events" });
    expect(loadingButton).toHaveAttribute("aria-busy", "true");
    expect(loadingButton).toBeDisabled();
    resolvePage(jsonResponse({ events: [], next_cursor: null }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Loading more audit events" })).not.toBeInTheDocument());
  });

  it("applies audit filters when the filter form is submitted with Enter", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(jsonResponse({ events: [], next_cursor: null }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const eventType = await screen.findByLabelText("Filter by event type");
    fireEvent.change(eventType, { target: { value: "member_banned" } });
    const form = eventType.closest("form");
    expect(form).not.toBeNull();
    expect(form).toHaveAttribute("aria-controls", "audit-event-list");
    expect(form).toHaveAccessibleName("Audit history filters");
    fireEvent.submit(form!);
    await waitFor(() => expect(fetchMock).toHaveBeenNthCalledWith(4,
      "/api/v1/guilds/10/audit?limit=10&event_type=member_banned",
      { credentials: "same-origin" }
    ));
    expect(screen.getByRole("button", { name: "Apply filters" })).toHaveAttribute("type", "submit");
    expect(screen.getByRole("button", { name: "Clear filters" })).toHaveAttribute("type", "button");
    expect(screen.getByRole("button", { name: "Refresh audit history" })).toHaveAttribute("type", "button");
  });


  it("preserves target-ID validation while unrelated audit filters are edited", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    fireEvent.change(await screen.findByLabelText("Filter by target ID"), { target: { value: "0" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Target ID must be a valid Discord snowflake.");
    fireEvent.change(screen.getByLabelText("Filter by event type"), { target: { value: "member_banned" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Target ID must be a valid Discord snowflake.");
    expect(screen.getByLabelText("Filter by target ID")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Filter by target ID")).toHaveAttribute("aria-describedby", "audit-filter-error");
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("preserves date-range validation while unrelated audit filters are edited", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    fireEvent.change(await screen.findByLabelText("Filter from date"), { target: { value: "2026-12-21T12:00" } });
    fireEvent.change(screen.getByLabelText("Filter to date"), { target: { value: "2026-12-20T12:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The audit date range is invalid.");
    fireEvent.change(screen.getByLabelText("Filter by event type"), { target: { value: "member_banned" } });
    expect(screen.getByRole("alert")).toHaveTextContent("The audit date range is invalid.");
    expect(screen.getByLabelText("Filter from date")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Filter to date")).toHaveAttribute("aria-describedby", "audit-filter-error");
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });


  it.each([
    ["actor", "not-a-number", "Filter by actor ID", "Actor ID must be a valid Discord snowflake.", "Filter by target ID", "456"],
    ["actor", "not-a-number", "Filter by actor ID", "Actor ID must be a valid Discord snowflake.", "Filter from date", "2026-12-19T12:00"],
    ["target", "0", "Filter by target ID", "Target ID must be a valid Discord snowflake.", "Filter by actor ID", "123"],
    ["target", "0", "Filter by target ID", "Target ID must be a valid Discord snowflake.", "Filter to date", "2026-12-22T12:00"],
    ["date", "2026-12-21T12:00", "Filter from date", "The audit date range is invalid.", "Filter by actor ID", "123"],
    ["date", "2026-12-21T12:00", "Filter from date", "The audit date range is invalid.", "Filter by target ID", "456"]
  ])("keeps %s validation visible when an unrelated field is edited", async (_kind, invalidValue, invalidLabel, message, editedLabel, editedValue) => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    fireEvent.change(await screen.findByLabelText(invalidLabel), { target: { value: invalidValue } });
    if (invalidLabel === "Filter from date") {
      fireEvent.change(screen.getByLabelText("Filter to date"), { target: { value: "2026-12-20T12:00" } });
    }
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    fireEvent.change(screen.getByLabelText(editedLabel), { target: { value: editedValue } });
    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(screen.getByLabelText(invalidLabel)).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText(invalidLabel)).toHaveAttribute("aria-describedby", "audit-filter-error");
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });


  it("keeps audit action focus while aria-disabled guards block overlapping requests", async () => {
    let resolveAuditResponse!: (response: Response) => void;
    const pendingAuditResponse = new Promise<Response>((resolve) => {
      resolveAuditResponse = resolve;
    });
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockReturnValueOnce(pendingAuditResponse);
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const auditRegion = await screen.findByRole("region", { name: "Audit history" });

    const applyButton = screen.getByRole("button", { name: "Apply filters" });
    applyButton.focus();
    fireEvent.click(applyButton);

    expect(applyButton).toHaveAttribute("aria-disabled", "true");
    expect(applyButton).toHaveFocus();
    fireEvent.click(applyButton);
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    fireEvent.click(screen.getByRole("button", { name: "Refresh audit history" }));
    expect(fetchMock).toHaveBeenCalledTimes(4);

    resolveAuditResponse(jsonResponse({ events: [], next_cursor: null }));
    await waitFor(() => expect(auditRegion).toHaveAttribute("aria-busy", "false"));
    expect(applyButton).toHaveFocus();
  });


  it.each([
    ["actor", "Filter by actor ID", "not-a-number", "Filter by actor ID", "123"],
    ["target", "Filter by target ID", "0", "Filter by target ID", "456"],
    ["date", "Filter from date", "2026-12-21T12:00", "Filter to date", "2026-12-22T12:00"]
  ])("keeps audit CSV export disabled for invalid %s filters and restores it after correction", async (_kind, invalidLabel, invalidValue, correctionLabel, correctedValue) => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    fireEvent.change(await screen.findByLabelText(invalidLabel), { target: { value: invalidValue } });
    if (invalidLabel === "Filter from date") {
      fireEvent.change(screen.getByLabelText("Filter to date"), { target: { value: "2026-12-20T12:00" } });
    }
    expect(screen.getByRole("link", { name: "Export CSV" })).toHaveAttribute("aria-disabled", "true");
    fireEvent.change(screen.getByLabelText(correctionLabel), { target: { value: correctedValue } });
    expect(screen.getByRole("link", { name: "Export CSV" })).toHaveAttribute("aria-disabled", "false");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });


  it.each([
    ["actor", "not-a-number", "Filter by actor ID", "Actor ID must be a valid Discord snowflake."],
    ["target", "0", "Filter by target ID", "Target ID must be a valid Discord snowflake."],
    ["date", "2026-12-20T12:00", "Filter to date", "The audit date range is invalid."]
  ])("moves focus to the %s field only after its validation alert is available", async (_kind, invalidValue, invalidLabel, message) => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    fireEvent.change(await screen.findByLabelText(invalidLabel), { target: { value: invalidValue } });
    if (invalidLabel === "Filter to date") {
      fireEvent.change(screen.getByLabelText("Filter from date"), { target: { value: "2026-12-21T12:00" } });
    }
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));

    const alert = await screen.findByRole("alert");
    const invalidField = screen.getByLabelText(invalidLabel);
    expect(alert).toHaveTextContent(message);
    expect(alert).toHaveAttribute("id", "audit-filter-error");
    expect(invalidField).toHaveAttribute("aria-invalid", "true");
    expect(invalidField).toHaveAttribute("aria-describedby", alert.id);
    expect(invalidField).toHaveFocus();
  });

  it("does not steal filter focus for an audit API error", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(jsonResponse({ message: "temporarily unavailable" }, 503));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    await screen.findByRole("region", { name: "Audit history" });
    await waitFor(() => expect(screen.getByRole("region", { name: "Audit history" })).toHaveAttribute("aria-busy", "false"));
    fireEvent.change(screen.getByLabelText("Filter by event type"), { target: { value: "member_banned" } });
    const applyButton = screen.getByRole("button", { name: "Apply filters" });
    applyButton.focus();
    fireEvent.click(applyButton);

    expect(await screen.findByRole("alert")).toHaveTextContent("Audit filters could not be applied.");
    expect(applyButton).toHaveFocus();
    expect(screen.getByLabelText("Filter by actor ID")).not.toHaveFocus();
    expect(screen.getByLabelText("Filter by target ID")).not.toHaveFocus();
    expect(screen.getByLabelText("Filter from date")).not.toHaveFocus();
    expect(screen.getByLabelText("Filter to date")).not.toHaveFocus();
  });


  it.each([
    ["actor", "Filter by actor ID", "not-a-number", "Filter by actor ID", "123"],
    ["target", "Filter by target ID", "0", "Filter by target ID", "456"],
    ["date", "Filter from date", "2026-12-21T12:00", "Filter to date", "2026-12-22T12:00"]
  ])("keeps keyboard focus on the %s field when its validation is corrected", async (_kind, invalidLabel, invalidValue, correctionLabel, correctedValue) => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    fireEvent.change(await screen.findByLabelText(invalidLabel), { target: { value: invalidValue } });
    if (invalidLabel === "Filter from date") {
      fireEvent.change(screen.getByLabelText("Filter to date"), { target: { value: "2026-12-20T12:00" } });
    }
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();

    const correctionField = screen.getByLabelText(correctionLabel);
    fireEvent.change(correctionField, { target: { value: correctedValue } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(correctionField).toHaveFocus();
    expect(correctionField).not.toHaveAttribute("aria-invalid", "true");
    expect(correctionField).not.toHaveAttribute("aria-describedby", "audit-filter-error");
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });


  it.each([
    ["actor", "Filter by actor ID", "not-a-number", "Filter from date", "2026-12-19T12:00", "Actor ID must be a valid Discord snowflake."],
    ["target", "Filter by target ID", "0", "Filter from date", "2026-12-19T12:00", "Target ID must be a valid Discord snowflake."],
    ["date", "Filter from date", "2026-12-21T12:00", "Filter by actor ID", "123", "The audit date range is invalid."]
  ])("does not steal focus from an edited draft while %s validation remains active", async (_kind, invalidLabel, invalidValue, editedLabel, editedValue, message) => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    await screen.findByLabelText("Filter by actor ID");
    if (invalidLabel === "Filter from date") {
      fireEvent.change(screen.getByLabelText("Filter to date"), { target: { value: "2026-12-20T12:00" } });
    }
    fireEvent.change(screen.getByLabelText(invalidLabel), { target: { value: invalidValue } });
    fireEvent.click(screen.getByRole("button", { name: "Apply filters" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(message);

    const editedField = screen.getByLabelText(editedLabel);
    editedField.focus();
    fireEvent.change(editedField, { target: { value: editedValue } });
    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(editedField).toHaveFocus();
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });


  it("lists, adds and deletes AutoMod keyword and domain rules", async () => {
    const existing = [{ id: 4, rule_type: "domain", value: "bad.example", enabled: true }];
    const fetchMock = vi.fn().mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({ automod_rules: existing })))
      .mockResolvedValueOnce(jsonResponse({ rule: { id: 5, rule_type: "keyword", value: "spam", enabled: true } }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    expect(await screen.findByText("bad.example")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Keyword"), { target: { value: " SPAM " } });
    fireEvent.click(screen.getByRole("button", { name: "Add rule" }));
    expect(await screen.findByText("spam")).toBeInTheDocument();
    const createCall = fetchMock.mock.calls.find(call => call[1]?.method === "POST");
    expect(createCall?.[0]).toBe("/api/v1/guilds/10/automod/rules");
    expect(JSON.parse(String(createCall?.[1]?.body))).toEqual({ rule_type: "keyword", value: " SPAM " });
    fireEvent.click(screen.getByRole("button", { name: "Delete AutoMod rule bad.example" }));
    await waitFor(() => expect(screen.queryByText("bad.example")).not.toBeInTheDocument());
    expect(fetchMock.mock.calls.some(call => call[0] === "/api/v1/guilds/10/automod/rules/4" && call[1]?.method === "DELETE")).toBe(true);
  });

  it("shows AutoMod rule conflict feedback", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(jsonResponse({ detail: "duplicate" }, 409)));
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    fireEvent.change(await screen.findByLabelText("Keyword"), { target: { value: "spam" } });
    fireEvent.click(screen.getByRole("button", { name: "Add rule" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("That AutoMod rule already exists.");
  });


  it("toggles an AutoMod rule and reflects the server-confirmed state", async () => {
    const rule = { id: 8, rule_type: "keyword", value: "spam", enabled: true };
    const fetchMock = vi.fn().mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({ automod_rules: [rule] })))
      .mockResolvedValueOnce(jsonResponse({ rule: { ...rule, enabled: false } }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const toggle = await screen.findByRole("button", { name: "Disable AutoMod rule spam" });
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(toggle);
    const disabledToggle = await screen.findByRole("button", { name: "Enable AutoMod rule spam" });
    expect(disabledToggle).toHaveTextContent("Disabled");
    expect(disabledToggle).toHaveAttribute("aria-pressed", "false");
    const updateCall = fetchMock.mock.calls.find(call => call[1]?.method === "PATCH" && String(call[0]).includes("/automod/rules/8"));
    expect(JSON.parse(String(updateCall?.[1]?.body))).toEqual({ enabled: false });
  });


  it("filters AutoMod rules by accent-insensitive text and rule type", async () => {
    const rules = [
      { id: 1, rule_type: "keyword", value: "café spam", enabled: true },
      { id: 2, rule_type: "domain", value: "bad.example", enabled: true }
    ];
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({ automod_rules: rules }))));
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    expect(await screen.findByText("café spam")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search AutoMod rules"), { target: { value: "cafe" } });
    expect(screen.getByText("café spam")).toBeInTheDocument();
    expect(screen.queryByText("bad.example")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search AutoMod rules"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Filter AutoMod rules by type"), { target: { value: "domain" } });
    expect(screen.getByText("bad.example")).toBeInTheDocument();
    expect(screen.queryByText("café spam")).not.toBeInTheDocument();
  });


  it("filters AutoMod rules by enabled or disabled state", async () => {
    const rules = [
      { id: 1, rule_type: "keyword", value: "active-word", enabled: true },
      { id: 2, rule_type: "domain", value: "paused.example", enabled: false }
    ];
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace({ automod_rules: rules }))));
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    expect(await screen.findByText("active-word")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Filter AutoMod rules by status"), { target: { value: "disabled" } });
    expect(screen.getByText("paused.example")).toBeInTheDocument();
    expect(screen.queryByText("active-word")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Filter AutoMod rules by status"), { target: { value: "enabled" } });
    expect(screen.getByText("active-word")).toBeInTheDocument();
    expect(screen.queryByText("paused.example")).not.toBeInTheDocument();
  });


it("focuses the target filter and avoids a request for an invalid snowflake", async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse(profile))
    .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
    .mockResolvedValueOnce(jsonResponse(workspace()));
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
  expect(await screen.findByText("Load moderation cases to view this server’s history.")).toBeInTheDocument();
  const targetInput = screen.getByLabelText("Filter moderation cases by target ID");
  fireEvent.change(targetInput, { target: { value: "not-a-snowflake" } });
  fireEvent.click(screen.getByRole("button", { name: "Apply case filters" }));
  expect(await screen.findByText("Target ID must be a valid Discord snowflake.")).toBeInTheDocument();
  expect(targetInput).toHaveFocus();
  expect(targetInput).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByRole("link", { name: "Export cases CSV" })).toHaveAttribute("aria-disabled", "true");
  expect(screen.getByRole("link", { name: "Export cases CSV" })).toHaveAttribute("tabindex", "-1");
  expect(fetchMock).toHaveBeenCalledTimes(3);
});

it("distinguishes an empty moderation result from history not yet loaded", async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse(profile))
    .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
    .mockResolvedValueOnce(jsonResponse(workspace()))
    .mockResolvedValueOnce(jsonResponse({ cases: [], next_cursor: null }));
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
  expect(await screen.findByText("Load moderation cases to view this server’s history.")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Load / refresh cases" }));
  expect(await screen.findByText("No moderation cases match the selected filters.")).toBeInTheDocument();
  expect(screen.queryByText("Load moderation cases to view this server’s history.")).not.toBeInTheDocument();
});

it("hides moderation case history when logs.view is not granted", async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse(profile))
    .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
    .mockResolvedValueOnce(jsonResponse(workspace({ can_view_audit: false, audit: null })));
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
  expect(await screen.findByText("Moderation case history requires the logs.view permission in Calypsa.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Load / refresh cases" })).not.toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Export cases CSV" })).not.toBeInTheDocument();
});

it("stops moderation pagination when the API cursor does not advance", async () => {
  const firstCase = { id: 9, case_number: 12, target_user_id: "123456789", moderator_user_id: "987654321", action: "ban", reason: "Repeated abuse", status: "completed", duration_seconds: null, created_at: "2026-12-20T10:00:00+00:00", expires_at: null, updated_at: "2026-12-20T10:00:00+00:00" };
  const secondCase = { ...firstCase, id: 8, case_number: 11 };
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse(profile))
    .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
    .mockResolvedValueOnce(jsonResponse(workspace()))
    .mockResolvedValueOnce(jsonResponse({ cases: [firstCase], next_cursor: 9 }))
    .mockResolvedValueOnce(jsonResponse({ cases: [secondCase], next_cursor: 12 }));
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
  fireEvent.click(await screen.findByRole("button", { name: "Load / refresh cases" }));
  expect(await screen.findByText(/#12 · BAN · completed/i)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Load more cases" }));
  expect(await screen.findByText(/#11 · BAN · completed/i)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Load more cases" })).not.toBeInTheDocument();
});

it.each([-1, 1.5, Number.MAX_SAFE_INTEGER + 1, "9"])(
  "does not enable moderation pagination after clearing filters with invalid cursor %s",
  async invalidCursor => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(profile))
      .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
      .mockResolvedValueOnce(jsonResponse(workspace()))
      .mockResolvedValueOnce(jsonResponse({ cases: [], next_cursor: invalidCursor }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    expect(await screen.findByText("Load moderation cases to view this server’s history.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear case filters" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
    expect(screen.queryByRole("button", { name: "Load more cases" })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(call => String(call[0]).includes("before_id="))).toBe(false);
  }
);

it("safely treats a malformed moderation cases collection as empty when clearing filters", async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse(profile))
    .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
    .mockResolvedValueOnce(jsonResponse(workspace()))
    .mockResolvedValueOnce(jsonResponse({ cases: { unexpected: true }, next_cursor: 9 }));
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
  expect(await screen.findByText("Load moderation cases to view this server’s history.")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Clear case filters" }));
  expect(await screen.findByText("No moderation cases match the selected filters.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Load more cases" })).toBeInTheDocument();
});

it("reports clipboard failures when copying moderation case details", async () => {
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText: vi.fn().mockRejectedValue(new Error("clipboard unavailable")) },
  });
  const cases = [{ id: 9, case_number: 12, target_user_id: "123456789", moderator_user_id: "987654321", action: "ban", reason: "Repeated abuse", status: "completed", duration_seconds: null, created_at: "2026-12-20T10:00:00+00:00", expires_at: null, updated_at: "2026-12-20T10:00:00+00:00" }];
  const fetchMock = vi.fn()
    .mockResolvedValueOnce(jsonResponse(profile))
    .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
    .mockResolvedValueOnce(jsonResponse(workspace()))
    .mockResolvedValueOnce(jsonResponse({ cases, next_cursor: null }));
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
  expect(await screen.findByText("Load moderation cases to view this server’s history.")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Load / refresh cases" }));
  expect(await screen.findByText(/#12 · BAN · completed/i)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Copy moderation case 12 details" }));
  expect(await screen.findByText("Moderation case details could not be copied.")).toHaveAttribute("role", "alert");
});

it("loads, filters and paginates moderation case history", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  const cases = [{ id: 9, case_number: 12, target_user_id: "123456789", moderator_user_id: "987654321", action: "ban", reason: "Repeated abuse", status: "completed", duration_seconds: null, created_at: "2026-12-20T10:00:00+00:00", expires_at: null, updated_at: "2026-12-20T10:00:00+00:00" }, { id: 10, case_number: 13, target_user_id: "123456789", moderator_user_id: "987654321", action: "timeout", reason: "Malformed expiry fixture", status: "completed", duration_seconds: 3600, created_at: "2026-12-20T10:00:00+00:00", expires_at: "not-a-date", updated_at: "2026-12-20T10:00:00+00:00" }];
  const fetchMock = vi.fn().mockResolvedValueOnce(jsonResponse(profile))
    .mockResolvedValueOnce(jsonResponse({ guilds: [guild] }))
    .mockResolvedValueOnce(jsonResponse(workspace()))
    .mockResolvedValueOnce(jsonResponse({ cases, next_cursor: 9 }))
    .mockResolvedValueOnce(jsonResponse({ cases: [{ ...cases[0] }, { ...cases[0], id: 8, case_number: 11 }], next_cursor: 9 }))
    .mockResolvedValueOnce(jsonResponse({ cases, next_cursor: 9 }));
  vi.stubGlobal("fetch", fetchMock);
  render(<App />);
  fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
  fireEvent.change(await screen.findByLabelText("Filter moderation cases by action"), { target: { value: "ban" } });
  fireEvent.change(screen.getByLabelText("Filter moderation cases by target ID"), { target: { value: "123456789" } });
  expect(screen.getByRole("link", { name: "Export cases CSV" })).toHaveAttribute("href", "/api/v1/guilds/10/moderation/cases/export?target_id=123456789&action=ban");
  fireEvent.click(screen.getByRole("button", { name: "Load / refresh cases" }));
  expect(await screen.findByText(/#12 · BAN · completed/i)).toBeInTheDocument();
  expect(screen.getByText(/Duration: Not timed · Expires: No expiry/i)).toBeInTheDocument();
  expect(screen.getByText(/Duration: 1h · Expires: Unknown/i)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Copy moderation case 12 details" }));
  await waitFor(() => expect(writeText).toHaveBeenCalledWith(expect.stringContaining('"target_user_id": "123456789"')));
  expect(screen.getByRole("button", { name: "Copy moderation case 12 details" })).toHaveTextContent("Copied");
  expect(fetchMock.mock.calls.some(call => String(call[0]).includes("/moderation/cases") && new URL(String(call[0]), "http://localhost").searchParams.get("action") === "ban")).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Load more cases" }));
  expect(await screen.findByText(/#11 · BAN · completed/i)).toBeInTheDocument();
  expect(screen.getAllByText(/#12 · BAN · completed/i)).toHaveLength(1);
  expect(screen.getByRole("list", { name: "Moderation cases" }).querySelectorAll("li")).toHaveLength(3);
  expect(screen.queryByRole("button", { name: "Load more cases" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Clear case filters" }));
  await waitFor(() => expect(fetchMock.mock.calls.some(call => String(call[0]).includes("/moderation/cases?limit=10"))).toBe(true));
  expect(screen.getByLabelText("Filter moderation cases by action")).toHaveValue("");
});
