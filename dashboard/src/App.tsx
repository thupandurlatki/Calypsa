import { useEffect, useState } from "react";

type DashboardUser = {
  user_id: string;
  username: string;
};

export default function App() {
  const [user, setUser] = useState<DashboardUser | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/v1/me", { credentials: "same-origin", signal: controller.signal })
      .then(async (response) => {
        if (response.status === 401) return null;
        if (!response.ok) throw new Error("The dashboard could not verify your session.");
        return (await response.json()) as DashboardUser;
      })
      .then((profile) => {
        if (profile) setUser(profile);
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) {
          setError(reason instanceof Error ? reason.message : "An unexpected error occurred.");
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, []);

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
            <p role="status" className="muted">Checking your session…</p>
          ) : user ? (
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
