import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { setCsrf } from "./api";
import { TestingSession } from "./functional/TestingSession";
import type { Session, SessionSetup } from "./functional/model";

afterEach(() => {
  cleanup();
  setCsrf(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const ID = "FTS-1";
const setup = (over: Partial<SessionSetup> = {}): SessionSetup => ({
  unavailable: "",
  scenarios: [{ scenario_id: "onboarding", title: "Multi-user onboarding", unavailable: "" }],
  investigate: false,
  sessions: [],
  ...over,
});
const scenario = (over: Partial<Session["scenarios"][number]> = {}): Session["scenarios"][number] => ({
  scenario_id: "onboarding",
  title: "Multi-user onboarding",
  status: "running",
  run_id: "FTR-1",
  summary: "",
  steps_total: 7,
  steps_passed: 2,
  steps_finished: 2,
  current_step: { title: "The colleague registers", actor: "New colleague" },
  ...over,
});
const session = (over: Partial<Session> = {}): Session => ({
  session_id: ID,
  status: "running",
  summary: "",
  requested_by: "Sri",
  requested_at: "2026-12-17T10:00:00Z",
  finished_at: null,
  stop_requested_by: null,
  scenarios: [scenario(), scenario({ scenario_id: "test_design", title: "Test design and coverage", status: "pending", run_id: null, current_step: null })],
  totals: { passed: 0, failed: 0, blocked: 0, cancelled: 0, running: 1, pending: 1, not_run: 0 },
  current_run_id: "FTR-1",
  bugs: [],
  coverage: [],
  never_tested: [],
  finished: false,
  ...over,
});
const finished = session({
  status: "failed",
  summary: "1 passed, 1 failed, 0 blocked of 2 scenarios.",
  finished_at: "2026-12-17T10:05:00Z",
  finished: true,
  current_run_id: null,
  scenarios: [
    scenario({ status: "failed", summary: "A step failed.", current_step: null }),
    scenario({ scenario_id: "test_design", title: "Test design and coverage", status: "passed", run_id: "FTR-2", current_step: null }),
  ],
  totals: { passed: 1, failed: 1, blocked: 0, cancelled: 0, running: 0, pending: 0, not_run: 0 },
  bugs: [
    {
      bug_id: "BUG-1", severity: "critical", feature: "Multi-user onboarding", run_id: "FTR-1", step: "The colleague registers",
      title: "Server error 500 on POST /api/auth/register", expected: "Registration grants nothing.", actual: "Expected: visible\nReceived: hidden",
      errors: ["D4: POST /api/auth/register answered 500"], cause: "", model_causes: [], recommendation: "Fix the server error.",
      reproduce: ["1. The colleague registers (as New colleague)"], screenshots: ["02-register.png"],
    },
  ],
  coverage: [{ feature: "Projects, features and releases", coverage: "no_scenario", not_checked: "Creating projects." }],
  never_tested: ["Real model inference: every run uses mocked inference."],
});

function serve(state: { setup: SessionSetup; session: Session }) {
  const calls: { url: string; method: string; body?: unknown; csrf?: string }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined, csrf: (init?.headers as Record<string, string>)?.["X-CSRF-Token"] });
      if (url.endsWith("/sessions") && method === "POST") {
        state.setup = setup({ sessions: [state.session] });
        return Response.json({ session_id: ID, status: "queued" }, { status: 202 });
      }
      if (url.endsWith("/sessions")) return Response.json(state.setup);
      if (url.endsWith(`/sessions/${ID}/stop`)) {
        state.session = { ...state.session, stop_requested_by: "Sri" };
        return Response.json({ session_id: ID, stopping: true }, { status: 202 });
      }
      if (url.endsWith(`/sessions/${ID}`)) return Response.json(state.session);
      return Response.json({ detail: "Not found." }, { status: 404 });
    }),
  );
  return calls;
}

describe("one-click functional testing", () => {
  it("starts every scenario with one click, shows progress, and stops on request", async () => {
    setCsrf("token");
    const calls = serve({ setup: setup(), session: session() });
    render(<TestingSession />);
    const button = await screen.findByRole("button", { name: "Run Functional Testing" });
    await screen.findByText(/No test has run yet. 1 scenarios are ready/);
    fireEvent.click(button);
    expect(await screen.findByText("0 of 2 scenarios finished")).toBeTruthy();
    const posted = calls.find((c) => c.method === "POST")!;
    expect([posted.url, posted.body, posted.csrf]).toEqual(["/api/functional-tests/sessions", {}, "token"]);
    const now = screen.getByText(/Testing now:/);
    expect(now.textContent).toBe("Testing now: Multi-user onboarding · step 3 of 7: The colleague registers (as New colleague)");
    expect(screen.getByRole("progressbar", { name: "Execution progress" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Run Functional Testing" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Download PDF Report" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Stop Test" }));
    expect(await screen.findByRole("button", { name: "Stopping…" })).toHaveProperty("disabled", true);
    expect(calls.filter((c) => c.url.endsWith("/stop"))).toHaveLength(1);
  });

  it("shows what failed, one report for the whole session, and what was not covered", async () => {
    serve({ setup: setup({ sessions: [finished] }), session: finished });
    render(<TestingSession />);
    const link = await screen.findByRole("link", { name: "Download PDF Report" });
    expect(link.getAttribute("href")).toBe("/api/functional-tests/sessions/FTS-1/report.pdf");
    const bugs = screen.getByRole("list", { name: "Detected bugs" });
    for (const text of ["Critical", "Server error 500 on POST /api/auth/register", "Registration grants nothing.", "D4: POST /api/auth/register answered 500", "Not established by the evidence."])
      expect(within(bugs).getByText(text)).toBeTruthy();
    expect(within(bugs).getByText(/Received: hidden/)).toBeTruthy();
    expect(screen.getByText("1 failed")).toBeTruthy();
    expect(screen.getByText("Projects, features and releases")).toBeTruthy();
    expect(screen.getByText("No test yet")).toBeTruthy();
    // Run again is offered once nothing is running; diagnostics are opened per scenario.
    expect(screen.getByRole("button", { name: "Run Functional Testing" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Diagnostics of Test design and coverage" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Stop Test" })).toBeNull();
  });

  it("offers one-click discovery and separate regression with no fabricated progress", async () => {
    setCsrf("token");
    const next = session({ strategy: "autonomous", scenarios: [] });
    const calls = serve({ setup: setup({ autonomous: true, cost_limit: 0.1 }), session: next });
    render(<TestingSession />);
    const mode = await screen.findByRole("combobox", { name: "Testing mode" });
    expect(mode).toHaveProperty("value", "autonomous");
    expect(screen.getByRole("option", { name: "Regression Testing" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Run Functional Testing" }));
    expect(await screen.findByRole("button", { name: "Stop Testing" })).toBeTruthy();
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ strategy: "autonomous" });
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("says why it cannot run, and does not offer to", async () => {
    serve({ setup: setup({ unavailable: "Microsoft Edge is not installed." }), session: session() });
    render(<TestingSession />);
    expect(await screen.findByText(/Microsoft Edge is not installed/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Run Functional Testing" })).toHaveProperty("disabled", true);
  });
});
