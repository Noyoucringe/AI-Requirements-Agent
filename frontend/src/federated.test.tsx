import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { setCsrf, type Connected, type FederatedStatus } from "./api";

/** The Firebase SDK never loads in tests; the popup step is replaced by this mock. */
class Cancelled extends Error {}
const federatedToken = vi.fn<(key: string) => Promise<string>>();
vi.mock("./firebase", () => ({
  clientConfigured: true,
  federatedToken: (key: string) => federatedToken(key),
  Cancelled,
  NeedsLinking: class NeedsLinking extends Error {},
}));

/** The shape of the calls these tests inspect: the path and the request options. */
type Fetch = (path: string, init?: RequestInit) => Promise<Response>;

const { Login } = await import("./Login");
const { AccountSecurity } = await import("./AccountSecurity");

const offered: FederatedStatus = {
  enabled: true,
  providers: {
    google: { available: true, configured: true, implemented: true, label: "Google" },
    microsoft: { available: false, configured: false, implemented: false, label: "Microsoft" },
  },
};

const connected = (linked: boolean): Connected => ({
  password: { linked: true, label: "Email and password" },
  providers: [
    {
      provider: "google.com",
      key: linked ? "google.com:uid-1" : null,
      label: "Google",
      linked,
      email: linked ? "reviewer@example.test" : null,
      linked_at: linked ? "2026-01-05T10:00:00Z" : null,
      available: true,
      configured: true,
      implemented: true,
      unsupported_reason: null,
    },
    {
      provider: "microsoft.com",
      key: null,
      label: "Microsoft",
      linked: false,
      email: null,
      linked_at: null,
      available: false,
      configured: false,
      implemented: false,
      unsupported_reason: "Microsoft sign-in is not available yet. It needs a single-tenant …",
    },
  ],
  last_login_provider: "password",
  last_login_at: "2026-01-06T08:30:00Z",
});

beforeEach(() => {
  federatedToken.mockReset();
});
afterEach(() => {
  cleanup();
  setCsrf(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const googleButton = () => screen.getByRole("button", { name: /Google/ }) as HTMLButtonElement;

it("offers Google only when the server can verify it, and exchanges the token for a session", async () => {
  const fetcher = vi.fn<Fetch>(async () =>
    Response.json({ authenticated: true, enforced: true, csrf: "c1" }),
  );
  vi.stubGlobal("fetch", fetcher);
  federatedToken.mockResolvedValue("verified-id-token");
  const onSignedIn = vi.fn();
  render(<Login configured federated={offered} onSignedIn={onSignedIn} />);
  // Microsoft stays explicitly unavailable.
  const microsoft = screen.getByRole("button", { name: /Microsoft/ }) as HTMLButtonElement;
  expect(microsoft.disabled).toBe(true);
  expect(microsoft.textContent).toContain("Coming soon");
  expect(googleButton().disabled).toBe(false);
  fireEvent.click(googleButton());
  await waitFor(() => expect(onSignedIn).toHaveBeenCalled());
  expect(federatedToken).toHaveBeenCalledWith("google");
  const [path, init] = fetcher.mock.calls[0] as [string, RequestInit];
  expect(path).toBe("/api/auth/federated");
  expect(JSON.parse(String(init.body))).toEqual({ id_token: "verified-id-token" });
  // The token is sent and discarded; it is never written to browser storage.
  expect(JSON.stringify({ ...localStorage })).not.toContain("verified-id-token");
});

it("shows Google as unavailable when the server cannot verify it", () => {
  render(<Login configured onSignedIn={vi.fn()} />);
  expect(googleButton().disabled).toBe(true);
  expect(googleButton().textContent).toContain("Coming soon");
});

it("stays silent when the sign-in window is closed and reports refusals plainly", async () => {
  federatedToken.mockRejectedValueOnce(new Cancelled("Sign-in was cancelled."));
  const fetcher = vi.fn<Fetch>(async () =>
    Response.json(
      { detail: "No workspace account has linked this Google identity." },
      { status: 403 },
    ),
  );
  vi.stubGlobal("fetch", fetcher);
  render(<Login configured federated={offered} onSignedIn={vi.fn()} />);
  fireEvent.click(googleButton());
  await waitFor(() => expect(googleButton().disabled).toBe(false));
  expect(screen.queryByRole("alert")).toBeNull();
  expect(fetcher).not.toHaveBeenCalled();

  federatedToken.mockResolvedValueOnce("verified-id-token");
  fireEvent.click(googleButton());
  expect((await screen.findByRole("alert")).textContent).toMatch(/has linked this Google identity/);
});

it("lists connected accounts and requires the password before linking", async () => {
  const fetcher = vi.fn(async (path: string, init?: RequestInit) =>
    (init?.method ?? "GET") === "GET"
      ? Response.json(connected(false))
      : Response.json(connected(true)),
  );
  vi.stubGlobal("fetch", fetcher);
  setCsrf("c1");
  federatedToken.mockResolvedValue("verified-id-token");
  render(<AccountSecurity email="reviewer@example.test" name="Reviewer" />);
  expect(await screen.findByText("Email and password")).toBeTruthy();
  expect(screen.getByText(/single-tenant/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Link Google" }));
  // Nothing happens, and no popup opens, until the password has been typed.
  expect((screen.getByRole("button", { name: "Link provider" }) as HTMLButtonElement).disabled).toBe(
    true,
  );
  expect(federatedToken).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("Account password"), { target: { value: "secret" } });
  fireEvent.click(screen.getByRole("button", { name: "Link provider" }));
  await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/now linked/));
  const [path, init] = fetcher.mock.calls[1] as [string, RequestInit];
  expect(path).toBe("/api/auth/identities");
  expect(JSON.parse(String(init.body))).toEqual({
    password: "secret",
    id_token: "verified-id-token",
  });
  expect((init.headers as Record<string, string>)["X-CSRF-Token"]).toBe("c1");
  expect(screen.getByText(/Linked as reviewer@example.test/)).toBeTruthy();
});

it("unlinks a provider with the password and says that its sessions ended", async () => {
  const fetcher = vi.fn(async (path: string, init?: RequestInit) =>
    (init?.method ?? "GET") === "GET"
      ? Response.json(connected(true))
      : Response.json(connected(false)),
  );
  vi.stubGlobal("fetch", fetcher);
  setCsrf("c1");
  render(<AccountSecurity email="reviewer@example.test" name="Reviewer" />);
  fireEvent.click(await screen.findByRole("button", { name: "Unlink Google" }));
  fireEvent.change(screen.getByLabelText("Account password"), { target: { value: "secret" } });
  fireEvent.click(screen.getByRole("button", { name: "Unlink provider" }));
  await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/no longer linked/));
  const [path, init] = fetcher.mock.calls[1] as [string, RequestInit];
  expect(path).toBe("/api/auth/identities/google.com/unlink");
  expect(JSON.parse(String(init.body))).toEqual({ password: "secret" });
  // No federated popup is involved in unlinking.
  expect(federatedToken).not.toHaveBeenCalled();
});

it("reports a provider account whose address does not match, and links nothing", async () => {
  const fetcher = vi.fn<Fetch>(async (path, init) =>
    (init?.method ?? "GET") === "GET"
      ? Response.json(connected(false))
      : Response.json(
          {
            detail:
              "That Google account signs in as a different email address than this workspace " +
              "account. Use the provider account with the same address.",
          },
          { status: 403 },
        ),
  );
  vi.stubGlobal("fetch", fetcher);
  setCsrf("c1");
  federatedToken.mockResolvedValue("verified-id-token");
  render(<AccountSecurity email="reviewer@example.test" name="Reviewer" />);
  fireEvent.click(await screen.findByRole("button", { name: "Link Google" }));
  // The confirmation step says which address is required before the popup is ever opened.
  const required = screen.getByText(/another address is refused/);
  expect(required.textContent).toContain("reviewer@example.test");
  fireEvent.change(screen.getByLabelText("Account password"), { target: { value: "secret" } });
  fireEvent.click(screen.getByRole("button", { name: "Link provider" }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/different email address/);
  expect(screen.getByRole("button", { name: "Link Google" })).toBeTruthy();
});

it("offers registration only when the server enables it, and keeps Microsoft unavailable", () => {
  const { unmount } = render(<Login configured federated={offered} onSignedIn={vi.fn()} />);
  expect(screen.queryByRole("button", { name: "Create an account" })).toBeNull();
  unmount();
  render(
    <Login configured federated={{ ...offered, registration: true }} onSignedIn={vi.fn()} />,
  );
  expect(googleButton().textContent).toContain("register on first use");
  fireEvent.click(screen.getByRole("button", { name: "Create an account" }));
  expect(screen.getByRole("button", { name: /Sign up with Google/ })).toBeTruthy();
  expect(screen.getByText("No separate password required.")).toBeTruthy();
  // Back to sign-in, with the password form intact.
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  expect(screen.getByLabelText("Password")).toBeTruthy();
});

it("registers a new Google user and never asks a Google-only account for a password", async () => {
  const fetcher = vi.fn<Fetch>(async () =>
    Response.json({ authenticated: true, enforced: true, csrf: "c1" }),
  );
  vi.stubGlobal("fetch", fetcher);
  federatedToken.mockResolvedValue("verified-id-token");
  const onSignedIn = vi.fn();
  render(
    <Login configured federated={{ ...offered, registration: true }} onSignedIn={onSignedIn} />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Create an account" }));
  fireEvent.click(screen.getByRole("button", { name: /Sign up with Google/ }));
  await waitFor(() => expect(onSignedIn).toHaveBeenCalled());
  expect(fetcher.mock.calls[0][0]).toBe("/api/auth/federated");

  cleanup();
  vi.stubGlobal(
    "fetch",
    vi.fn<Fetch>(async () => Response.json({ ...connected(true), password: { linked: false, label: "Email and password" } })),
  );
  setCsrf("c1");
  render(<AccountSecurity email="user.a@gmail.com" name="User A" hasPassword={false} />);
  expect(await screen.findByText(/signs in with Google only/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Unlink Google" }));
  expect(screen.getByText(/no QCOE password, so there is nothing to confirm/)).toBeTruthy();
  expect(screen.queryByLabelText("Account password")).toBeNull();
});
