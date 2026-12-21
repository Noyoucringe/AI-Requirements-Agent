import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { setCsrf } from "./api";
import { FunctionalWorkspace } from "./functional/FunctionalWorkspace";
import type { AccessMe } from "./access/model";
import type { Catalog } from "./Projects";

afterEach(() => {
  cleanup();
  setCsrf(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const reply = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const catalog = { projects: [{ project_id: "P1", name: "Golf" }] } as unknown as Catalog;
const me = { account: { name: "Su" }, memberships: [], capabilities: { projects: [], organization: [] } } as unknown as AccessMe;
const environment = (current: boolean) => ({
  environment_id: "TE-1", project_id: "P1", name: "Golf staging", type: "staging", base_url: "https://golf.example",
  scope: { paths: ["/"] }, allowed_writes: [], auth: { method: "none" }, read_only: true,
  authorization: { state: current ? "authorized" : "pending", current },
});

function serve(calls: string[], current: boolean, connection: object) {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push((init?.method ?? "GET") + " " + url);
    if (url.includes("/environments/TE-1/connect")) return reply({ environment_id: "TE-1", ...connection });
    if (url.includes("/environments/TE-1/validate")) return reply({ ok: true, checks: [{ name: "Type", ok: true, detail: "staging" }] });
    if (url.includes("/environments")) return reply({ types: ["staging"], environments: [environment(current)] });
    if (url.includes("/functional-tests/sessions")) return reply({ unavailable: "", scenarios: [], investigate: false, sessions: [], autonomous: true, cost_limit: 1 });
    return reply({});
  }));
}

describe("AI Functional Testing workspace", () => {
  it("checks a chosen application and says what is wrong when it cannot be reached", async () => {
    const calls: string[] = [];
    serve(calls, true, { state: "tunnel_sign_in", ok: false, message: "The Dev Tunnel asks for a sign-in." });
    render(<FunctionalWorkspace me={me} catalog={catalog}
      held={new Set(["functional_tests.run_all", "testing_environments.read", "testing_environments.manage"])} />);
    fireEvent.change(await screen.findByLabelText("Application"), { target: { value: "TE-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Validate Connection" }));
    expect(await screen.findByText("The Dev Tunnel asks for a sign-in.")).toBeTruthy();
    expect(calls.some((c) => c.startsWith("POST") && c.endsWith("/environments/TE-1/connect"))).toBe(true);
    expect(screen.getByText(/Browser emulation is not native mobile/)).toBeTruthy();
    // Every device is an emulation, and says so; choosing one explains what it can and cannot find.
    expect(screen.getByRole("option", { name: /iPhone.*browser emulation/ })).toHaveProperty("disabled", false);
    fireEvent.change(screen.getByLabelText("Device"), { target: { value: "iphone" } });
    expect(await screen.findByText(/does not run a native Android or iOS app/)).toBeTruthy();
  });

  it("offers one consolidated report from the latest finished session of each device", async () => {
    const row = (id: string, device: string, status = "failed") => ({ session_id: id, status, summary: "Done", strategy: "autonomous", device,
      environment: { environment_id: "TE-1", name: "Golf staging" }, requested_by: "Su", requested_at: "2026-12-21T09:00:00Z", finished_at: "2026-12-21T09:05:00Z" });
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.includes("/environments")) return reply({ types: ["staging"], environments: [environment(true)] });
      if (/\/functional-tests\/sessions\/FTS-/.test(url)) {
        return reply({ ...row("FTS-b", "android"), scenarios: [], totals: { passed: 0, failed: 0, blocked: 0, cancelled: 0, running: 0, pending: 0, not_run: 0 },
          bugs: [], coverage: [], never_tested: [], finished: true, stop_requested_by: null, current_run_id: null });
      }
      if (url.includes("/functional-tests/sessions")) {
        return reply({ unavailable: "", scenarios: [], investigate: false, autonomous: true, cost_limit: 1,
          sessions: [row("FTS-b", "android"), row("FTS-a", "desktop"), row("FTS-old", "android"), { ...row("FTS-run", "iphone", "running"), finished_at: null }] });
      }
      return reply({});
    }));
    render(<FunctionalWorkspace me={me} catalog={catalog}
      held={new Set(["functional_tests.run_all", "testing_environments.read"])} />);
    fireEvent.change(await screen.findByLabelText("Application"), { target: { value: "TE-1" } });
    const group = await screen.findByRole("group", { name: "Consolidated report" });
    const pdf = group.querySelector("a[href*='consolidated.pdf']") as HTMLAnchorElement;
    expect(pdf.getAttribute("href")).toBe("/api/functional-tests/reports/consolidated.pdf?sessions=FTS-a&sessions=FTS-b");
    expect(group.textContent).toMatch(/not native apps/);
  });

  it("imports a smoke suite, approves exactly what was imported, then runs it on the chosen application", async () => {
    const calls: { method: string; url: string; body?: unknown }[] = [];
    const suite = { suite_id: "SMK-" + "a".repeat(24), name: "suite.csv", state: "pending_review", version: 1,
      cases: [{ case_id: "TC-1", title: "Open the list", steps: [{}], problems: [] }] };
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ method: init?.method ?? "GET", url, body: typeof init?.body === "string" ? JSON.parse(init.body) : init?.body });
      if (url.endsWith("/smoke") && init?.method === "POST") return reply(suite, 201);
      if (url.endsWith("/approve")) return reply({ suite_id: suite.suite_id, state: "approved", version: 2 });
      if (url.endsWith("/functional-tests/sessions") && init?.method === "POST") return reply({ session_id: "FTS-1", status: "queued" }, 202);
      if (url.includes("/environments")) return reply({ types: ["staging"], environments: [environment(true)] });
      if (url.includes("/functional-tests/sessions")) return reply({ unavailable: "", scenarios: [], investigate: false, sessions: [], autonomous: true, cost_limit: 1 });
      return reply({});
    }));
    render(<FunctionalWorkspace me={me} catalog={catalog}
      held={new Set(["functional_tests.run_all", "testing_environments.read", "testing_environments.manage"])} />);
    fireEvent.change(await screen.findByLabelText("Application"), { target: { value: "TE-1" } });
    const file = new File(["Case ID,Title,Steps\nTC-1,Open the list,open /"], "suite.csv", { type: "text/csv" });
    fireEvent.change(await screen.findByLabelText(/Spreadsheet of cases/), { target: { files: [file] } });
    expect(await screen.findByText(/1 cases · waiting for approval/)).toBeTruthy();
    // The testing panel appears once. (Siblings sharing a key made a real browser pile up panels over time; only the
    // browser script workspace-visual.mjs sees that, because it happens on later re-renders.)
    expect(screen.getAllByRole("button", { name: /Run Functional Testing|Starting/ })).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Run smoke suite" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Approve exactly these cases" }));
    fireEvent.click(await screen.findByRole("button", { name: "Run smoke suite" }));
    await screen.findByText(/smoke suite is running/);
    const start = calls.find((c) => c.method === "POST" && c.url.endsWith("/functional-tests/sessions"));
    expect(start?.body).toEqual({ strategy: "smoke", environment_id: "TE-1", suite_id: suite.suite_id, device: "desktop" });
    // The client adds the /api prefix itself; a path that already has it reaches nothing (a real browser found this).
    expect(calls.filter((c) => c.url.startsWith("/api/api/"))).toEqual([]);
  });

  it("does not start testing on an application that is not authorized", async () => {
    serve([], false, {});
    render(<FunctionalWorkspace me={me} catalog={catalog}
      held={new Set(["functional_tests.run_all", "testing_environments.read"])} />);
    fireEvent.change(await screen.findByLabelText("Application"), { target: { value: "TE-1" } });
    expect(await screen.findByText(/not currently authorized/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Run Functional Testing" })).toBeNull();
  });

  it("lets a person without access ask for it, shows the waiting message, then unlocks without a new sign-in", async () => {
    let state = "none";
    const calls: string[] = [];
    const project = () => ({ project_id: "P1", name: "Golf", state, request_id: state === "none" ? null : "FAR-1",
      decision_reason: "", can_request: state === "none" || state === "rejected" });
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push((init?.method ?? "GET") + " " + url);
      if (url.endsWith("/access/status")) return reply({ default: false, projects: [project()] });
      if (url.endsWith("/access/requests") && init?.method === "POST") { state = "pending"; return reply({ request_id: "FAR-1" }, 201); }
      if (url.endsWith("/access/environments")) return reply({ environments: state === "granted" ? [{ ...environment(true), available: true }] : [] });
      if (url.includes("/functional-tests/sessions")) return reply({ unavailable: "", scenarios: [], investigate: false, sessions: [], autonomous: true, cost_limit: 1 });
      return reply({});
    }));
    render(<FunctionalWorkspace me={me} catalog={catalog} held={new Set(["functional_tests.read", "functional_tests.discover"])} />);
    expect(await screen.findByText(/do not have access to run functional tests yet/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Run Functional Testing" })).toBeNull();
    expect(screen.queryByLabelText("Application")).toBeNull();
    fireEvent.change(await screen.findByLabelText(/Why you need it/), { target: { value: "Release check" } });
    fireEvent.click(screen.getByRole("button", { name: "Request access" }));
    expect(await screen.findByText(/Your request to access the AI Functional Testing Agent has been sent to the Super User\. Please wait for approval\./)).toBeTruthy();
    const post = calls.find((c) => c.startsWith("POST") && c.endsWith("/access/requests"));
    expect(post).toBeTruthy();
    state = "granted";
    // The next status read unlocks the page: the application list and the run controls appear, no new sign-in.
    expect(await screen.findByLabelText("Application", {}, { timeout: 9000 })).toBeTruthy();
    expect(await screen.findByText(/Access granted\./)).toBeTruthy();
    expect(screen.queryByText(/do not have access to run functional tests yet/)).toBeNull();
  }, 20000);

  it("shows the Super User the requests and sends each decision to the server", async () => {
    const calls: string[] = [];
    const row = { request_id: "FAR-1", project_id: "P1", project_name: "Golf", requester: { account_id: "A1", name: "Pat Member", email: "pat@example.test" },
      role: "Project Member", reason: "Release check", status: "pending", requested_at: "2026-12-21T10:00:00Z", decided_at: null, decided_by: null, decision_reason: "" };
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push((init?.method ?? "GET") + " " + url + (init?.body ? " " + init.body : ""));
      if (url.endsWith("/access/requests")) return reply({ counts: { pending: 1, approved: 0, rejected: 0, revoked: 0 }, requests: [row] });
      if (url.includes("/access/requests/FAR-1/")) return reply({ ...row, status: "rejected" });
      if (url.includes("/environments")) return reply({ types: ["staging"], environments: [] });
      if (url.includes("/functional-tests/sessions")) return reply({ unavailable: "", scenarios: [], investigate: false, sessions: [], autonomous: true, cost_limit: 1 });
      return reply({});
    }));
    render(<FunctionalWorkspace me={me} catalog={catalog} held={new Set(["functional_tests.run_all", "testing_environments.read"])} />);
    expect(await screen.findByText("Pat Member")).toBeTruthy();
    expect(screen.getByText(/1 waiting/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Reason for Pat Member"), { target: { value: "Not this sprint" } });
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    await vi.waitFor(() => expect(calls.some((c) => c.startsWith("POST") && c.includes("/FAR-1/reject") && c.includes("Not this sprint"))).toBe(true));
  });
});
