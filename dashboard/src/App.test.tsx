import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "./App";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Calypsa dashboard", () => {
  it("shows an accessible loading state while checking the session", async () => {
    let resolveSession!: (response: Response) => void;
    const pendingSession = new Promise<Response>((resolve) => { resolveSession = resolve; });
    vi.stubGlobal("fetch", vi.fn().mockReturnValue(pendingSession));
    render(<App />);
    expect(screen.getByRole("status")).toHaveTextContent("Checking your session and servers");
    resolveSession(new Response(null, { status: 401 }));
    expect(await screen.findByRole("link", { name: /continue with discord/i })).toBeInTheDocument();
  });

  it("shows Discord sign-in when no session exists", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 401 })));
    render(<App />);
    expect(await screen.findByRole("link", { name: /continue with discord/i })).toHaveAttribute(
      "href", "/auth/discord/login"
    );
  });

  it("loads manageable servers, selects one and signs out", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ user_id: "12345", username: "calypsa-user" }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ guilds: [
          { id: "10", name: "Managed Server", icon: null, is_owner: true, can_manage: true }
        ] }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({
          guild: { id: "10", name: "Managed Server", icon: null, is_owner: true, can_manage: true },
          configuration: { configured: true, enabled: true },
          can_manage_settings: true,
          can_view_audit: true,
          can_manage_automod: true
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ settings: {
          raid_enabled: false, raid_join_threshold: 8, raid_window_seconds: 10,
          anti_nuke_enabled: false, nuke_action_threshold: 3, nuke_window_seconds: 10,
          honeypot_channel_id: null, alert_channel_id: null
        } }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ settings: {
          enabled: false, spam_threshold: 5, spam_window_seconds: 8,
          mention_limit: 5, emoji_limit: 10, max_attachments: 5,
          block_links: false, block_invites: true
        } }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ events: [
          { id: 1, event_type: "member_banned", actor_id: "123", target_id: "456", details: {}, created_at: "2026-12-20T12:00:00Z" }
        ], next_cursor: 90 }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ events: [
          { id: 90, event_type: "role_updated", actor_id: "123", target_id: "789", details: {}, created_at: "2026-12-20T11:00:00Z" }
        ], next_cursor: null }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ guild_id: "10", enabled: false, changed: true }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);

    expect(await screen.findByText("calypsa-user")).toBeInTheDocument();
    expect(screen.getByText("Discord ID · 12345")).toBeInTheDocument();
    const server = await screen.findByRole("button", { name: /managed server/i });
    fireEvent.click(server);
    expect(server).toHaveAttribute("aria-pressed", "true");
    const overview = await screen.findByRole("region", { name: "Server overview" });
    expect(overview).toHaveTextContent("Managed Server");
    expect(overview).toHaveTextContent("Initialized");
    expect(overview).toHaveTextContent("Enabled");
    expect(await screen.findByText("member banned")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Enable raid protection" })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenNthCalledWith(4, "/api/v1/guilds/10/security", {
      credentials: "same-origin"
    });
    expect(fetchMock).toHaveBeenNthCalledWith(5, "/api/v1/guilds/10/automod", {
      credentials: "same-origin"
    });
    expect(fetchMock).toHaveBeenNthCalledWith(6, "/api/v1/guilds/10/audit?limit=10", {
      credentials: "same-origin"
    });
    fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByText("role updated")).toBeInTheDocument();
    expect(fetchMock).toHaveBeenNthCalledWith(7, "/api/v1/guilds/10/audit?limit=10&before_id=90", {
      credentials: "same-origin"
    });
    expect(fetchMock).toHaveBeenNthCalledWith(3, "/api/v1/guilds/10", {
      credentials: "same-origin"
    });
    fireEvent.click(screen.getByRole("button", { name: "Disable Calypsa" }));
    await waitFor(() => expect(overview).toHaveTextContent("Disabled"));
    expect(fetchMock).toHaveBeenNthCalledWith(8, "/api/v1/guilds/10/settings", {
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

  it("shows an empty state when the user has no manageable servers", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ user_id: "12345", username: "viewer" }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ guilds: [] }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )));
    render(<App />);
    expect(await screen.findByText(/no servers with manage server or administrator access/i)).toBeInTheDocument();
  });

  it("shows a safe error when session lookup fails", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("network unavailable")));
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent("network unavailable");
  });


  it("hides the availability toggle when Calypsa RBAC denies settings access", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ user_id: "12345", username: "manager" }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ guilds: [
          { id: "10", name: "Managed Server", icon: null, is_owner: false, can_manage: true }
        ] }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({
          guild: { id: "10", name: "Managed Server", icon: null, is_owner: false, can_manage: true },
          configuration: { configured: true, enabled: true },
          can_manage_settings: false
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      )));
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    expect(await screen.findByText(/requires the security.manage permission/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /disable calypsa/i })).not.toBeInTheDocument();
  });

  it("does not optimistically change availability when the save request fails", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ user_id: "12345", username: "owner" }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ guilds: [
          { id: "10", name: "Managed Server", icon: null, is_owner: true, can_manage: true }
        ] }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({
          guild: { id: "10", name: "Managed Server", icon: null, is_owner: true, can_manage: true },
          configuration: { configured: true, enabled: true },
          can_manage_settings: true,
          can_view_audit: false
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ settings: {
          raid_enabled: false, raid_join_threshold: 8, raid_window_seconds: 10,
          anti_nuke_enabled: false, nuke_action_threshold: 3, nuke_window_seconds: 10,
          honeypot_channel_id: null, alert_channel_id: null
        } }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(null, { status: 503 })));
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    const overview = await screen.findByRole("region", { name: "Server overview" });
    fireEvent.click(await screen.findByRole("button", { name: "Disable Calypsa" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The server setting could not be updated.");
    expect(overview).toHaveTextContent("Enabled");
    expect(screen.getByRole("button", { name: "Disable Calypsa" })).toBeInTheDocument();
  });
});


  it("shows a safe message when selected server details cannot be loaded", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ user_id: "12345", username: "admin" }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ guilds: [
          { id: "10", name: "Managed Server", icon: null, is_owner: false, can_manage: true }
        ] }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(null, { status: 503 })));
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /managed server/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Server details are temporarily unavailable.");
  });


  it("ignores a late server response after another server is selected", async () => {
    let resolveFirst!: (response: Response) => void;
    const firstDetails = new Promise<Response>((resolve) => { resolveFirst = resolve; });
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/v1/me") {
        return Promise.resolve(new Response(
          JSON.stringify({ user_id: "12345", username: "admin" }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        ));
      }
      if (url === "/api/v1/guilds") {
        return Promise.resolve(new Response(
          JSON.stringify({ guilds: [
            { id: "10", name: "First Server", icon: null, is_owner: true, can_manage: true },
            { id: "20", name: "Second Server", icon: null, is_owner: true, can_manage: true }
          ] }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        ));
      }
      if (url === "/api/v1/guilds/10") return firstDetails;
      if (url === "/api/v1/guilds/20") {
        return Promise.resolve(new Response(
          JSON.stringify({
            guild: { id: "20", name: "Second Server", icon: null, is_owner: true, can_manage: true },
            configuration: { configured: true, enabled: true },
            can_manage_settings: true,
            can_view_audit: false
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        ));
      }
      return Promise.resolve(new Response(null, { status: 404 }));
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /first server/i }));
    fireEvent.click(await screen.findByRole("button", { name: /second server/i }));
    const overview = await screen.findByRole("region", { name: "Server overview" });
    expect(overview).toHaveTextContent("Second Server");
    resolveFirst(new Response(
      JSON.stringify({
        guild: { id: "10", name: "First Server", icon: null, is_owner: true, can_manage: true },
        configuration: { configured: true, enabled: true },
        can_manage_settings: true,
        can_view_audit: false
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    ));
    await waitFor(() => expect(overview).toHaveTextContent("Second Server"));
    expect(overview).not.toHaveTextContent("First Server");
  });


  it("loads and saves RBAC-protected security settings", async () => {
    const initial = {
      raid_enabled: false, raid_join_threshold: 8, raid_window_seconds: 10,
      anti_nuke_enabled: false, nuke_action_threshold: 3, nuke_window_seconds: 10,
      honeypot_channel_id: "123456789012345678", alert_channel_id: null
    };
    const updated = {
      ...initial, raid_enabled: true, raid_join_threshold: 12,
      honeypot_channel_id: "987654321098765432"
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ user_id: "12345", username: "security-admin" }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ guilds: [
          { id: "10", name: "Security Server", icon: null, is_owner: true, can_manage: true }
        ] }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({
          guild: { id: "10", name: "Security Server", icon: null, is_owner: true, can_manage: true },
          configuration: { configured: true, enabled: true },
          can_manage_settings: true, can_view_audit: false
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ settings: initial }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ settings: updated, changed: true }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /security server/i }));
    const raid = await screen.findByRole("checkbox", { name: "Enable raid protection" });
    fireEvent.click(raid);
    fireEvent.change(screen.getByLabelText("Raid join threshold"), { target: { value: "12" } });
    const honeypotChannel = screen.getByLabelText("Honeypot channel ID");
    expect(honeypotChannel).toHaveValue("123456789012345678");
    fireEvent.change(honeypotChannel, { target: { value: "987654321098765432" } });
    fireEvent.click(screen.getByRole("button", { name: "Save security settings" }));
    await waitFor(() => expect(fetchMock).toHaveBeenNthCalledWith(5, "/api/v1/guilds/10/security", {
      method: "PATCH",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(updated)
    }));
    await waitFor(() => expect(screen.getByRole("checkbox", { name: "Enable raid protection" })).toBeChecked());
  });


  it("loads and saves AutoMod settings only for users with automod.manage", async () => {
    const initial = {
      enabled: false, spam_threshold: 5, spam_window_seconds: 8,
      mention_limit: 5, emoji_limit: 10, max_attachments: 5,
      block_links: false, block_invites: true
    };
    const updated = { ...initial, enabled: true, spam_threshold: 7 };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ user_id: "12345", username: "automod-admin" }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ guilds: [
          { id: "10", name: "AutoMod Server", icon: null, is_owner: true, can_manage: true }
        ] }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({
          guild: { id: "10", name: "AutoMod Server", icon: null, is_owner: true, can_manage: true },
          configuration: { configured: true, enabled: true },
          can_manage_settings: false, can_view_audit: false, can_manage_automod: true
        }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ settings: initial }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ settings: updated, changed: true }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    fireEvent.click(await screen.findByRole("button", { name: /automod server/i }));
    const enabled = await screen.findByRole("checkbox", { name: "Enable AutoMod" });
    fireEvent.click(enabled);
    fireEvent.change(screen.getByLabelText("Spam threshold"), { target: { value: "7" } });
    fireEvent.click(screen.getByRole("button", { name: "Save AutoMod settings" }));
    await waitFor(() => expect(fetchMock).toHaveBeenNthCalledWith(5, "/api/v1/guilds/10/automod", {
      method: "PATCH",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(updated)
    }));
    await waitFor(() => expect(screen.getByRole("checkbox", { name: "Enable AutoMod" })).toBeChecked());
  });
