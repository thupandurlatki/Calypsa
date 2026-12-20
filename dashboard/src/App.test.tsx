import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "./App";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Calypsa dashboard", () => {
  it("shows Discord sign-in when no session exists", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 401 })));
    render(<App />);
    expect(await screen.findByRole("link", { name: /continue with discord/i })).toHaveAttribute(
      "href", "/auth/discord/login"
    );
  });

  it("shows the authenticated user and signs out", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(
        JSON.stringify({ user_id: "12345", username: "calypsa-user" }),
        { status: 200, headers: { "Content-Type": "application/json" } }
      ))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);

    expect(await screen.findByText("calypsa-user")).toBeInTheDocument();
    expect(screen.getByText("Discord ID · 12345")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(screen.getByRole("link", { name: /continue with discord/i })).toBeInTheDocument());
    expect(fetchMock).toHaveBeenLastCalledWith("/auth/logout", {
      method: "POST", credentials: "same-origin"
    });
  });

  it("shows a safe error when session lookup fails", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("network unavailable")));
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent("network unavailable");
  });
});
