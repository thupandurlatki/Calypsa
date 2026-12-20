import { useEffect, useState } from "react";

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
};

export default function App() {
  const [user, setUser] = useState<DashboardUser | null>(null);
  const [guilds, setGuilds] = useState<DashboardGuild[]>([]);
  const [selectedGuildId, setSelectedGuildId] = useState<string | null>(null);
  const [selectedOverview, setSelectedOverview] = useState<DashboardGuildOverview | null>(null);
  const [overviewLoading, setOverviewLoading] = useState(false);
  const [settingsBusy, setSettingsBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    async function loadDashboard() {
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
        if (!controller.signal.aborted) {
          setError(reason instanceof Error ? reason.message : "An unexpected error occurred.");
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }
    void loadDashboard();
    return () => controller.abort();
  }, []);

  async function selectGuild(guildId: string) {
    setSelectedGuildId(guildId);
    setSelectedOverview(null);
    setOverviewLoading(true);
    setError("");
    try {
      const response = await fetch(`/api/v1/guilds/${encodeURIComponent(guildId)}`, {
        credentials: "same-origin"
      });
      if (response.status === 404) throw new Error("You no longer have management access to this server.");
      if (!response.ok) throw new Error("Server details are temporarily unavailable.");
      setSelectedOverview((await response.json()) as DashboardGuildOverview);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "An unexpected error occurred.");
    } finally {
      setOverviewLoading(false);
    }
  }

  async function toggleCalypsaAvailability() {
    if (!selectedOverview) return;
    setSettingsBusy(true);
    setError("");
    try {
      const enabled = !selectedOverview.configuration.enabled;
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
      setSelectedOverview((current) => current ? {
        ...current,
        configuration: { ...current.configuration, configured: true, enabled: result.enabled }
      } : current);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "An unexpected error occurred.");
    } finally {
      setSettingsBusy(false);
    }
  }

  async function logout() {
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
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "An unexpected error occurred.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="Calypsa home">
          <span className="brand-mark">C</span>
          <span>CALYPSA</span>
        </a>
        <span className="topbar-label">SERVER MANAGEMENT</span>
      </header>

      <section className="hero" aria-labelledby="page-title">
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
              <section className="guild-section" aria-labelledby="guild-heading">
                <div className="guild-heading">
                  <div>
                    <span className="panel-label">SERVER ACCESS</span>
                    <h2 id="guild-heading">Servers you manage</h2>
                  </div>
                  <span className="guild-count">{guilds.length} AVAILABLE</span>
                </div>
                {guilds.length ? (
                  <div className="guild-grid">
                    {guilds.map((guild) => (
                      <button
                        className="guild-card"
                        key={guild.id}
                        aria-pressed={selectedGuildId === guild.id}
                        onClick={() => void selectGuild(guild.id)}
                      >
                        <span className="guild-avatar">{guild.name.slice(0, 1).toUpperCase()}</span>
                        <span className="guild-copy">
                          <strong>{guild.name}</strong>
                          <small>{guild.is_owner ? "Owner" : "Manage Server"}</small>
                        </span>
                        <span className="guild-arrow" aria-hidden="true">↗</span>
                      </button>
                    ))}
                  </div>
                ) : (
                  <p className="empty-state">No servers with Manage Server or Administrator access were found.</p>
                )}
                {overviewLoading && <p className="muted" role="status">Loading server details…</p>}
                {selectedOverview && (
                  <section className="guild-overview" aria-label="Server overview">
                    <div>
                      <span className="panel-label">SELECTED SERVER</span>
                      <h3>{selectedOverview.guild.name}</h3>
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
                    {selectedOverview.can_manage_settings && selectedOverview.configuration.enabled !== null && (
                      <button
                        className="secondary-button settings-toggle"
                        onClick={() => void toggleCalypsaAvailability()}
                        disabled={settingsBusy}
                      >
                        {settingsBusy
                          ? "Saving…"
                          : selectedOverview.configuration.enabled ? "Disable Calypsa" : "Enable Calypsa"}
                      </button>
                    )}
                    {!selectedOverview.can_manage_settings && (
                      <p className="owner-note">Requires the security.manage permission in Calypsa.</p>
                    )}
                  </section>
                )}
              </section>
            </>
          ) : (
            <div className="sign-in">
              <div>
                <span className="panel-label">GET STARTED</span>
                <strong>Connect your Discord account</strong>
                <span className="muted">Authentication is handled securely by Discord.</span>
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
