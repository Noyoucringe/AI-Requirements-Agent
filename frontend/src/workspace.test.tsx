import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { api, setCsrf, tokenCoverage, type UsageTotals } from "./api";
import { ControlCenter } from "./ControlCenter";
import { History } from "./History";
import { Logo } from "./Brand";
import { Login } from "./Login";
import { Previews } from "./Modules";

afterEach(() => {
  cleanup();
  setCsrf(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("validates the sign-in form and reports invalid credentials without keeping the password", async () => {
  const fetcher = vi.fn(async () =>
    Response.json({ detail: "Incorrect email or password." }, { status: 401 }),
  );
  vi.stubGlobal("fetch", fetcher);
  const onSignedIn = vi.fn();
  render(<Login configured onSignedIn={onSignedIn} />);
  fireEvent.click(screen.getByRole("button", { name: "Sign In" }));
  expect(screen.getByText("Enter your email address.")).toBeTruthy();
  expect(screen.getByText("Enter your password.")).toBeTruthy();
  expect(fetcher).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "admin@example.test" } });
  const password = screen.getByLabelText("Password") as HTMLInputElement;
  fireEvent.change(password, { target: { value: "wrong-password" } });
  expect(password.type).toBe("password");
  fireEvent.click(screen.getByRole("button", { name: "Show password" }));
  expect(password.type).toBe("text");
  fireEvent.click(screen.getByRole("button", { name: "Sign In" }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/Incorrect email or password/);
  expect(password.value).toBe("");
  expect(onSignedIn).not.toHaveBeenCalled();
  // Single sign-on is shown as unavailable, never as a working option.
  for (const name of [/Microsoft/, /Google/])
    expect((screen.getByRole("button", { name }) as HTMLButtonElement).disabled).toBe(true);
  // No credential is ever written to browser storage.
  expect(JSON.stringify({ ...localStorage })).not.toContain("wrong-password");
});

it("explains how to create the first account when none is configured", () => {
  vi.stubGlobal("fetch", vi.fn());
  render(<Login configured={false} onSignedIn={() => {}} />);
  expect(screen.getByText(/python -m backend\.account/)).toBeTruthy();
});

it("sends the in-memory CSRF token on state-changing requests only and signals expired sessions", async () => {
  const fetcher = vi.fn(async (url: string) =>
    url === "/api/requirements"
      ? Response.json({ detail: "Sign in to continue." }, { status: 401 })
      : Response.json({ ok: true }),
  );
  vi.stubGlobal("fetch", fetcher);
  setCsrf("token-1");
  await api("/settings");
  await api("/settings", { method: "PUT", body: "{}" });
  const [getCall, putCall] = fetcher.mock.calls as unknown as [string, RequestInit | undefined][];
  expect(new Headers(getCall[1]?.headers).get("X-CSRF-Token")).toBeNull();
  expect(new Headers(putCall[1]?.headers).get("X-CSRF-Token")).toBe("token-1");
  const expired = vi.fn();
  window.addEventListener("auth-required", expired);
  await expect(api("/requirements")).rejects.toThrow(/Sign in to continue/);
  expect(expired).toHaveBeenCalledTimes(1);
  window.removeEventListener("auth-required", expired);
});

const project = (id: string, name: string, counts: Record<string, number>) => ({
  project_id: id,
  name,
  description: "",
  counts,
});

it("builds the Control Center only from live catalog counts", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url.endsWith("/projects")
          ? [
              project("p1", "Library", { total: 5, pending: 3, approved: 2, rejected: 0, features: 2, releases: 1, analyses: 1, failed: 1, active: 0 }),
              project("p2", "Payroll", { total: 0, pending: 0, approved: 0, rejected: 0, features: 0, releases: 0, analyses: 0, failed: 0, active: 0 }),
            ]
          : [],
      ),
    ),
  );
  const go = vi.fn();
  const openProject = vi.fn();
  render(<ControlCenter go={go} openProject={openProject} startIn={() => {}} />);
  const metrics = await screen.findByRole("region", { name: "Workspace metrics" });
  await waitFor(() =>
    expect(metrics.textContent).toBe(
      "Total projects2Total requirements5Pending review3Approved2",
    ),
  );
  expect(screen.getByText("3 requirements awaiting review")).toBeTruthy();
  expect(screen.getByText("1 failed analysis")).toBeTruthy();
  expect(screen.getByText("Payroll has no features or releases")).toBeTruthy();
  const table = screen.getByRole("table", { name: "Project provisioning" });
  expect(within(table).getByText("Ready")).toBeTruthy();
  expect(within(table).getByText("Needs setup")).toBeTruthy();
  // Administration modules are previews, never working controls.
  expect((screen.getByRole("button", { name: /Manage Users & Roles/ }) as HTMLButtonElement).disabled).toBe(true);
  expect((screen.getByRole("button", { name: /Manage Integrations/ }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(within(table).getByRole("button", { name: "Payroll" }));
  expect(openProject).toHaveBeenCalledWith("p2");
});

it("never presents a rejected catalog request as an empty workspace", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      url.includes("/access/me")
        ? Response.json({ pending_access: false, migration_required: false, memberships: [] })
        : Response.json({ detail: "You do not have permission to do this." }, { status: 403 }),
    ),
  );
  render(<ControlCenter go={() => {}} openProject={() => {}} startIn={() => {}} />);
  expect((await screen.findByRole("alert")).textContent).toContain("could not be loaded");
  const metrics = screen.getByRole("region", { name: "Workspace metrics" });
  expect(metrics.textContent).toBe("Total projects–Total requirements–Pending review–Approved–");
  expect(screen.queryByText("No projects yet")).toBeNull();
  expect(screen.queryByText("No actions needed")).toBeNull();
  expect(screen.getByText("Projects unavailable")).toBeTruthy();
});

it("explains an account with no assigned access instead of offering an empty workspace", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url.includes("/access/me") ? { pending_access: true, migration_required: true, memberships: [] } : [],
      ),
    ),
  );
  render(<ControlCenter go={() => {}} openProject={() => {}} startIn={() => {}} />);
  expect((await screen.findByRole("status")).textContent).toContain("no access assigned");
  expect(screen.getByText("No access assigned")).toBeTruthy();
  expect(screen.queryByText("No projects yet")).toBeNull();
});

it("shows withheld requirement figures as a dash, never as zero", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) =>
      Response.json(
        url.endsWith("/projects")
          ? [{ project_id: "p1", name: "Restricted", description: "", counts: { features: 1, releases: 1 }, restricted_counts: ["requirements", "analyses"] }]
          : [],
      ),
    ),
  );
  render(<ControlCenter go={() => {}} openProject={() => {}} startIn={() => {}} />);
  const metrics = await screen.findByRole("region", { name: "Workspace metrics" });
  await waitFor(() => expect(metrics.textContent).toBe("Total projects1Total requirements–Pending review–Approved–"));
  expect(screen.queryByText("0 requirements awaiting review")).toBeNull();
});

it("lists analysis history with current counts, partial tokens and confirmed deletion", async () => {
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push((init?.method ?? "GET") + " " + url);
      if (url.includes("/catalog/")) return Response.json([]);
      if (url.startsWith("/api/analyses?"))
        return Response.json([
          {
            session_id: "s1",
            session_title: "Library intake",
            status: "completed",
            stage: "Ready for review",
            created_at: "2026-12-01T10:00:00Z",
            source_count: 3,
            count: 6,
            evaluated_count: 3,
            unevaluated_count: 1,
            summary: "",
            usage: {
              provider: "groq",
              model: "openai/gpt-oss-120b",
              input_tokens: 100,
              output_tokens: null,
              total_tokens: 140,
              requests: 4,
              retries: 0,
              inference_seconds: 2,
              analysis_seconds: 12.4,
              tokens_available: true,
              token_coverage: "partial",
            },
          },
          {
            session_id: "s2",
            session_title: "Running intake",
            status: "processing",
            stage: "Analyzing source chunk 1",
            created_at: "2026-12-02T10:00:00Z",
            source_count: 1,
            count: 0,
            summary: "",
          },
        ]);
      return Response.json({ status: "deleted" });
    }),
  );
  const onReview = vi.fn();
  const context = { project_id: "p1", feature_id: "", release_id: "" };
  render(<History context={context} onContext={() => {}} onReview={onReview} />);
  const row = (await screen.findByRole("button", { name: "Library intake" })).closest("tr")!;
  expect(within(row).getByText("4")).toBeTruthy();
  expect(within(row).getByText("of 6 generated")).toBeTruthy();
  expect(within(row).getByText("3 of 4")).toBeTruthy();
  expect(within(row).getByText(/partial/)).toBeTruthy();
  expect(within(row).getByText("12.4s")).toBeTruthy();
  const running = screen.getByRole("button", { name: "Running intake" }).closest("tr")!;
  expect(within(running).queryByRole("button", { name: "Review" })).toBeNull();
  expect((within(running).getByRole("button", { name: "Delete Running intake" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(within(row).getByRole("button", { name: "Review" }));
  expect(onReview).toHaveBeenCalledWith("s1");
  fireEvent.click(within(row).getByRole("button", { name: "Delete Library intake" }));
  fireEvent.click(screen.getByRole("button", { name: "Delete permanently" }));
  await waitFor(() => expect(calls).toContain("DELETE /api/analyses/s1?project_id=p1"));
  // Every history request is scoped to the active project.
  expect(calls.filter((c) => c.includes("/api/analyses")).every((c) => c.includes("project_id=p1"))).toBe(true);
});

it("marks administration modules as planned previews without data", () => {
  render(<Previews page="users" />);
  expect(screen.getByRole("heading", { name: "Users & Roles", level: 1 })).toBeTruthy();
  expect(screen.getAllByText(/Planned capability/).length).toBeGreaterThan(0);
  expect(screen.getByText(/shows no users, events, connections or metrics/)).toBeTruthy();
});

it("recovers the wordmark after changing to an available theme logo", () => {
  const { rerender } = render(<Logo surface="dark" />);
  fireEvent.error(screen.getByAltText("Thought Frameworks"));
  expect(screen.queryByRole("img")).toBeNull();
  rerender(<Logo surface="light" />);
  expect(screen.getByAltText("Thought Frameworks").getAttribute("src")).toContain("black-text");
});

it("does not infer complete token accounting from legacy totals", () => {
  expect(tokenCoverage({ tokens_available: true, total_tokens: 12 } as UsageTotals)).toBe("partial");
  expect(tokenCoverage()).toBe("unavailable");
});
