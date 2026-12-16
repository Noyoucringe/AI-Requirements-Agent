import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { setCsrf } from "./api";
import { permissionsOf, type AccessMe } from "./access/model";
import { visiblePages } from "./access/route";
import { workspaceFor } from "./workspaces/registry";
import { FunctionalTests, type Plan, type Run } from "./functional/FunctionalTests";

afterEach(() => {
  cleanup();
  setCsrf(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const PERMS = ["functional_tests.read", "functional_tests.run"];
const me = (over: Partial<AccessMe> = {}): AccessMe => ({
  account: { account_id: "A1", name: "Quinn" },
  organization: { organization_id: "O", name: "Org" },
  trusted: null,
  pending_access: false,
  migration_required: false,
  features: { functional_tests: true },
  memberships: [
    { membership_id: "M", role_id: "quality_engineer", role_label: "Quality Engineer", scope_type: "project", scope_id: "P1", permissions: PERMS },
  ],
  personas: ["quality_engineer"],
  workspaces: [{ role_id: "quality_engineer", label: "Quality Engineer" }],
  workspace_role: "quality_engineer",
  capabilities: {
    organization: [],
    portfolios: [],
    projects: [{ project_id: "P1", name: "Library Catalogue", portfolio_id: null, lifecycle_status: "active", unassigned: true, permissions: PERMS }],
  },
  ...over,
});

const steps = [
  { step_id: "one", title: "The Super User signs in", actor: "super_user" },
  { step_id: "two", title: "The colleague registers", actor: "colleague" },
];
const plan = (over: Partial<Plan> = {}): Plan => ({
  plan_id: "FTP-1",
  project_name: "Library Catalogue",
  instruction: "Check onboarding",
  status: "ready",
  blocked: null,
  scenario: { title: "Multi-user onboarding", expected_behaviour: "Registration grants nothing.", steps },
  criteria: [{ criterion_id: "ONB-AC1", text: "A visitor sees only sign-in.", requested: true }],
  reference_criteria: [{ requirement_id: "REQ-1", version: 2, title: "Wait", ref: "AC-1", text: "Then they wait." }],
  explanation: "Onboarding covers it.",
  limits: { run_timeout_seconds: 300, environment: "A throwaway copy." },
  planner: { model: "test-model", requests: 1, tokens: 100 },
  ...over,
});
const run = (over: Partial<Run> = {}): Run => ({
  run_id: "FTR-1",
  project_id: "P1",
  scenario: "onboarding",
  title: "Multi-user onboarding",
  status: "running",
  summary: "",
  requested_by: { name: "Quinn" },
  requested_at: "2026-12-16T10:00:00Z",
  planned_steps: steps,
  steps: [{ seq: 1, step_id: "one", status: "passed" }, { seq: 2, step_id: "two", status: "running" }],
  checks: [],
  criteria: [],
  evidence: [],
  can_stop: true,
  stop_requested_by: null,
  ...over,
});

function serve(opts: { plan?: Plan; runs?: Run[]; rows?: Run[] }) {
  const queue = [...(opts.runs ?? [run()])];
  const calls: { url: string; method: string; body?: unknown; csrf?: string }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      const headers = (init?.headers ?? {}) as Record<string, string>;
      calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined, csrf: headers["X-CSRF-Token"] });
      if (url === "/api/functional-tests/plans") return Response.json(opts.plan ?? plan(), { status: 201 });
      if (url.endsWith("/plans/FTP-1/run")) return Response.json({ run_id: "FTR-1", status: "queued" }, { status: 202 });
      if (url.endsWith("/stop")) return Response.json({ run_id: "FTR-1", stopping: true }, { status: 202 });
      if (url === "/api/functional-tests/runs") return Response.json(opts.rows ?? []);
      if (url === "/api/functional-tests/runs/FTR-1") return Response.json(queue.length > 1 ? queue.shift() : queue[0]);
      return Response.json({ detail: "Not found." }, { status: 404 });
    }),
  );
  return calls;
}

async function createPlan() {
  fireEvent.change(screen.getByLabelText("What should be tested?"), { target: { value: "Check onboarding" } });
  fireEvent.click(screen.getByRole("button", { name: "Create plan" }));
}

describe("functional tests page", () => {
  it("is offered only when the server runs the feature and the role holds the permission", () => {
    const def = workspaceFor("quality_engineer")!;
    const keys = (value: AccessMe) => visiblePages(def, permissionsOf(value, def.role)).map((p) => p.key);
    expect(keys(me())).toContain("functional");
    expect(keys(me({ features: { functional_tests: false } }))).not.toContain("functional");
    expect(keys(me({ memberships: [] }))).not.toContain("functional");
    expect(workspaceFor("business_analyst")!.pages.some((p) => p.key === "functional")).toBe(false);
  });

  it("shows the plan for review and runs nothing until it is started", async () => {
    setCsrf("token");
    const calls = serve({ runs: [run()] });
    render(<FunctionalTests me={me()} />);
    expect(screen.getByRole("button", { name: "Create plan" })).toHaveProperty("disabled", true);
    await createPlan();
    const preview = await screen.findByRole("region", { name: "Plan for review" });
    expect(within(preview).getByText("The colleague registers")).toBeTruthy();
    expect(within(preview).getByText("Asked for")).toBeTruthy();
    expect(within(preview).getByText(/This run does not verify them/)).toBeTruthy();
    expect(calls.find((c) => c.url === "/api/functional-tests/plans")).toMatchObject({
      method: "POST",
      csrf: "token",
      body: { instruction: "Check onboarding", project_id: "P1" },
    });
    expect(calls.some((c) => c.url.endsWith("/run"))).toBe(false);

    fireEvent.click(within(preview).getByRole("button", { name: /Start run/ }));
    const report = await screen.findByRole("region", { name: "Multi-user onboarding" });
    expect(within(report).getByRole("progressbar").getAttribute("aria-valuenow")).toBe("1");
    fireEvent.click(within(report).getByRole("button", { name: /Stop run/ }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/functional-tests/runs/FTR-1/stop" && c.method === "POST")).toBe(true));
  });

  it("states why an instruction is blocked and offers no way to start it", async () => {
    serve({
      plan: plan({
        status: "blocked",
        scenario: null,
        criteria: [],
        reference_criteria: [],
        blocked: { reason: "unsupported", message: "No scenario covers refunds.", question: "", unsupported: ["refunds"] },
      }),
    });
    render(<FunctionalTests me={me()} />);
    await createPlan();
    const blocked = await screen.findByRole("region", { name: "Blocked" });
    expect(within(blocked).getByRole("alert").textContent).toContain("Not supported");
    expect(within(blocked).getByText("refunds")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Start run/ })).toBeNull();
  });

  it("picks up a run in progress and shows the evidence report when it finishes", async () => {
    const finished = run({
      status: "passed",
      can_stop: false,
      summary: "2 steps and 1 database checks passed.",
      steps: [
        { seq: 1, step_id: "one", status: "passed", screenshots: ["01-a.png"], observations: ["Signed in."] },
        { seq: 2, step_id: "two", status: "passed" },
      ],
      criteria: [{ criterion_id: "ONB-AC1", text: "A visitor sees only sign-in.", verdict: "passed" }],
      checks: [{ check: "no model was called", passed: true, detail: "" }],
      evidence: [{ name: "01-a.png", bytes: 1 }, { name: "summary.json", bytes: 2 }],
    });
    serve({ runs: [run(), finished], rows: [run()] });
    render(<FunctionalTests me={me()} />);
    const report = await screen.findByRole("region", { name: "Multi-user onboarding" });
    expect(within(report).queryByRole("img")).toBeNull();
    await waitFor(() => expect(within(report).getByText(/Database checks: 1 of 1 passed/)).toBeTruthy(), { timeout: 4000 });
    expect(within(report).getByRole("img").getAttribute("src")).toBe("/api/functional-tests/runs/FTR-1/evidence/01-a.png");
    expect(within(report).getByRole("link", { name: "summary.json" }).getAttribute("href")).toBe(
      "/api/functional-tests/runs/FTR-1/evidence/summary.json",
    );
    expect(within(report).queryByRole("button", { name: /Stop run/ })).toBeNull();
  });
});
