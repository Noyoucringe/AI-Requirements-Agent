import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { setCsrf } from "./api";
import { permissionsOf, type AccessMe } from "./access/model";
import { visiblePages } from "./access/route";
import { workspaceFor } from "./workspaces/registry";
import { FunctionalTests, type HistoryEntry, type Plan, type Report, type Run } from "./functional/FunctionalTests";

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
  environment: { environment_id: "isolated", title: "Isolated throwaway copy" },
  instruction: "Check onboarding",
  status: "ready",
  blocked: null,
  scenario: { title: "Multi-user onboarding", expected_behaviour: "Registration grants nothing.", steps },
  criteria: [{ criterion_id: "ONB-AC1", text: "A visitor sees only sign-in.", requested: true }],
  reference_criteria: [{ requirement_id: "REQ-1", version: 2, title: "Wait", ref: "AC-1", text: "Then they wait." }],
  explanation: "Onboarding covers it.",
  limits: { run_timeout_seconds: 300, environment: "A throwaway copy." },
  planner: { model: "test-model", requests: 2, retries: 1, tokens: 100, cost_usd: 0.0012 },
  ...over,
});
const run = (over: Partial<Run> = {}): Run => ({
  run_id: "FTR-1",
  project_id: "P1",
  scenario: "onboarding",
  title: "Multi-user onboarding",
  instruction: "Check onboarding",
  status: "running",
  summary: "",
  requested_by: { name: "Quinn" },
  requested_at: "2026-12-16T10:00:00Z",
  planned_steps: steps,
  steps: [{ seq: 1, step_id: "one", status: "passed" }, { seq: 2, step_id: "two", status: "running" }],
  checks: [],
  criteria: [],
  evidence: [],
  reviews: [],
  can_stop: true,
  can_review: false,
  stop_requested_by: null,
  ...over,
});
const entry = (over: Partial<HistoryEntry> = {}): HistoryEntry => ({
  kind: "run",
  id: "FTR-1",
  project_id: "P1",
  project_name: "Library Catalogue",
  title: "Multi-user onboarding",
  instruction: "Check onboarding",
  status: "running",
  summary: "",
  requested_by: "Quinn",
  requested_at: "2026-12-16T10:00:00Z",
  review: null,
  blocked: null,
  ...over,
});
const report: Report = {
  totals: { passed: 3, failed: 1, blocked: 2, cancelled: 1 },
  pass_rate: 0.75,
  projects: [{ project_id: "P1", project_name: "Library Catalogue", counts: { passed: 3, failed: 1 }, pass_rate: 0.75 }],
  results: [
    {
      run_id: "FTR-9",
      project_name: "Library Catalogue",
      title: "Multi-user onboarding",
      status: "failed",
      summary: "Step 'The colleague registers' failed.",
      requested_at: "2026-12-16T10:00:00Z",
      criteria: [{ criterion_id: "ONB-AC2", text: "Registration grants nothing.", verdict: "failed" }],
      review: null,
    },
  ],
};

function serve(opts: { plan?: Plan; runs?: Run[]; history?: HistoryEntry[] } = {}) {
  const queue = [...(opts.runs ?? [run()])];
  const calls: { url: string; method: string; body?: unknown; csrf?: string }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      const headers = (init?.headers ?? {}) as Record<string, string>;
      calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined, csrf: headers["X-CSRF-Token"] });
      if (url === "/api/functional-tests/config")
        return Response.json({
          environments: [{ environment_id: "isolated", title: "Isolated test copy on this server", description: "A throwaway copy.", unavailable: "" }],
          modes: [
            { mode: "live", title: "Live preview", description: "Shown on this page.", unavailable: "" },
            { mode: "visible", title: "Visible browser window", description: "A window opens.", unavailable: "" },
          ],
          spending: { planning: { allowance_usd: 1, spent_usd: 0.0012 }, application: { allowance_usd: 5, spent_usd: 1 } },
        });
      if (url === "/api/functional-tests/scenarios")
        return Response.json([
          { scenario_id: "test_design", title: "Test scenario and test case management", description: "Engineer writes, reviewer approves.", unavailable: "" },
          { scenario_id: "onboarding", title: "Multi-user onboarding", description: "A newcomer waits.", unavailable: "The web client is not built." },
        ]);
      if (url === "/api/functional-tests/plans") return Response.json(opts.plan ?? plan(), { status: 201 });
      if (url.endsWith("/plans/FTP-1/run")) return Response.json({ run_id: "FTR-1", status: "queued" }, { status: 202 });
      if (url.endsWith("/stop")) return Response.json({ run_id: "FTR-1", stopping: true }, { status: 202 });
      if (url.endsWith("/review")) return Response.json({ run_id: "FTR-1" }, { status: 201 });
      if (url === "/api/functional-tests/runs/FTR-1/live")
        return Response.json({
          active: true, status: "running", mode: "live", mode_note: "", frame: 7, actor: "reviewer",
          actors: ["quality_engineer", "reviewer"], path: "/#/test-design", viewport: { width: 1000, height: 500 },
          action: { actor: "reviewer", action: "click", element: 'button "Approve"', box: [100, 50, 200, 40], cursor: [150, 70], at: "2026-12-16T10:00:00Z" },
          step: { seq: 2, title: "The reviewer approves", status: "running", actor: "reviewer" }, events: [], error: "",
        });
      if (url === "/api/functional-tests/runs/FTR-1/diagnostics") {
        const event = { actor: "reviewer", step_id: null, at: "2026-12-16T10:00:00Z", slow: false, why: "" };
        return Response.json({
          network: [
            { ...event, seq: 1, kind: "network", class: "expected", method: "GET", path: "/api/auth/session", status: 401, duration_ms: 4 },
            { ...event, seq: 2, kind: "network", class: "unexpected", method: "POST", path: "/api/orders", status: 500, duration_ms: 12, detail: "Broken." },
            { ...event, seq: 3, kind: "network", class: "ok", method: "GET", path: "/api/fine", status: 200, duration_ms: 3 },
          ],
          console: [{ ...event, seq: 4, kind: "exception", class: "unexpected", message: "TypeError: nope" }],
          elements: [{ ...event, seq: 5, kind: "dom", class: "ok", path: "/#/orders", headings: ["h1 Orders"], messages: [], dialogs: [], buttons: [{ name: "Save", disabled: true }], fields: [], rows: 0 }],
          findings: [{ cause: "The server failed while handling a request.", evidence: ["D2"], step_id: null }],
          analysis: null,
          can_analyze: true,
        });
      }
      if (url.endsWith("/analysis"))
        return Response.json(
          { hypotheses: [{ cause: "Saving fails on the server.", evidence: ["D2"], confidence: "high", next_check: "Read the log." }], dropped: 1, unavailable: "", model: "model-a" },
          { status: 201 },
        );
      if (url === "/api/functional-tests/history") return Response.json(opts.history ?? []);
      if (url === "/api/functional-tests/report") return Response.json(report);
      if (url === "/api/functional-tests/runs/FTR-1") return Response.json(queue.length > 1 ? queue.shift() : queue[0]);
      return Response.json({ detail: "Not found." }, { status: 404 });
    }),
  );
  return calls;
}

/** The same person holding only the given permissions on the project. */
const holding = (role: string, permissions: string[]) =>
  me({
    memberships: [{ membership_id: "M", role_id: role, role_label: role, scope_type: "project", scope_id: "P1", permissions }],
    capabilities: {
      organization: [],
      portfolios: [],
      projects: [{ project_id: "P1", name: "Library Catalogue", portfolio_id: null, lifecycle_status: "active", unassigned: true, permissions }],
    },
  });

async function createPlan() {
  fireEvent.change(screen.getByLabelText("What should be tested?"), { target: { value: "Check onboarding" } });
  fireEvent.click(screen.getByRole("button", { name: "Generate test plan" }));
}

describe("functional testing page", () => {
  it("starts in the chosen mode and shows the running browser with the real cursor and element", async () => {
    setCsrf("token");
    const calls = serve();
    render(<FunctionalTests me={me()} />);
    fireEvent.change(await screen.findByLabelText("Execution mode"), { target: { value: "visible" } });
    await createPlan();
    const preview = await screen.findByRole("region", { name: "Plan for review" });
    fireEvent.click(within(preview).getByRole("button", { name: /Start test/ }));
    const live = await screen.findByRole("region", { name: "Live preview" });
    expect(calls.find((c) => c.url.endsWith("/plans/FTP-1/run"))!.body).toEqual({ mode: "visible" });
    const picture = await within(live).findByRole("img", { name: "Browser of reviewer" });
    expect(picture.getAttribute("src")).toBe("/api/functional-tests/runs/FTR-1/live/frame?n=7");
    expect(within(live).getByTestId("ft-cursor").style.left).toBe("15%");
    expect(within(live).getByTestId("ft-cursor").style.top).toBe("14%");
    expect(within(live).getByTestId("ft-box").style.width).toBe("20%");
    expect(within(live).getByText("/#/test-design")).toBeTruthy();
    expect(within(live).getByText(/Clicked button "Approve"/)).toBeTruthy();
    expect(within(live).getByText("reviewer (shown)")).toBeTruthy();
  });

  it("offers the PDF report and the screenshots of a finished run, and no preview", async () => {
    const calls = serve({
      history: [entry({ status: "passed" })],
      runs: [run({ status: "passed", evidence: [{ name: "01-done.png", bytes: 10 }] })],
    });
    render(<FunctionalTests me={me()} />);
    const row = (await screen.findByText("Multi-user onboarding", { selector: "b" })).closest("tr")!;
    fireEvent.click(within(row).getByRole("button"));
    const link = await screen.findByRole("link", { name: "Download PDF report" });
    expect(link.getAttribute("href")).toBe("/api/functional-tests/runs/FTR-1/report.pdf");
    expect(screen.getByRole("link", { name: "01-done.png" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Live preview" })).toBeNull();
    expect(calls.some((c) => c.url.endsWith("/live"))).toBe(false);
  });

  it("shows what the developer tools saw and asks the model only when told to", async () => {
    setCsrf("token");
    const calls = serve({ history: [entry({ status: "failed" })], runs: [run({ status: "failed" })] });
    render(<FunctionalTests me={me()} />);
    const row = (await screen.findByText("Multi-user onboarding", { selector: "b" })).closest("tr")!;
    fireEvent.click(within(row).getByRole("button"));
    const panel = await screen.findByRole("region", { name: "Diagnostics" });
    expect(await within(panel).findByText("POST /api/orders")).toBeTruthy();
    fireEvent.click(within(panel).getByLabelText("Only problems and slow requests"));
    expect(within(panel).queryByText("GET /api/fine")).toBeNull();
    expect(within(panel).queryByText("GET /api/auth/session")).toBeNull();
    fireEvent.click(within(panel).getByRole("tab", { name: /Console/ }));
    expect(within(panel).getByText("TypeError: nope")).toBeTruthy();
    fireEvent.click(within(panel).getByRole("tab", { name: "Elements" }));
    expect(within(panel).getByText("Save (disabled)")).toBeTruthy();
    fireEvent.click(within(panel).getByRole("tab", { name: "Failure analysis" }));
    expect(within(panel).getByText("The server failed while handling a request.")).toBeTruthy();
    expect(calls.some((c) => c.url.endsWith("/analysis"))).toBe(false);
    fireEvent.click(within(panel).getByRole("button", { name: "Investigate with the model" }));
    expect(await within(panel).findByText("Saving fails on the server.")).toBeTruthy();
    expect(within(panel).getByText(/unverified, high confidence/)).toBeTruthy();
    expect(calls.find((c) => c.url.endsWith("/analysis"))!.csrf).toBe("token");
  });

  it("lets a registered scenario be chosen, sending its name and no instruction", async () => {
    const calls = serve({ plan: plan({ instruction: "", planner: { model: null, requests: 0, retries: 0, tokens: null, cost_usd: null } }) });
    render(<FunctionalTests me={me()} />);
    const choose = await screen.findByLabelText("Scenario");
    expect(screen.getByRole("option", { name: "Multi-user onboarding" })).toHaveProperty("disabled", true);
    fireEvent.change(choose, { target: { value: "test_design" } });
    expect(screen.queryByLabelText("What should be tested?")).toBeNull();
    expect(screen.getByText(/Choosing it uses no model/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Generate test plan" }));
    const preview = await screen.findByRole("region", { name: "Plan for review" });
    expect(within(preview).getByText(/No model\. The run itself/)).toBeTruthy();
    expect(within(preview).getByText("None: you chose the scenario.")).toBeTruthy();
    const sent = calls.find((c) => c.url === "/api/functional-tests/plans")!.body;
    expect(sent).toEqual({ scenario_id: "test_design", environment_id: "isolated", project_id: "P1" });
    expect(calls.some((c) => c.url.endsWith("/run"))).toBe(false);
  });

  it("says when a run's evidence was removed instead of linking to missing files", async () => {
    serve({
      history: [entry({ status: "passed" })],
      runs: [run({ status: "passed", evidence_removed_at: "2026-12-16T10:00:00Z", steps: [{ seq: 1, step_id: "one", status: "passed", screenshots: ["01.png"] }] })],
    });
    render(<FunctionalTests me={me()} />);
    const row = (await screen.findByText("Multi-user onboarding", { selector: "b" })).closest("tr")!;
    fireEvent.click(within(row).getByRole("button"));
    expect(await screen.findByText(/removed under the retention limit/)).toBeTruthy();
    expect(screen.queryByRole("img", { name: /Screenshot/ })).toBeNull();
  });

  it("is offered only when the server runs the feature and the role holds a permission for it", () => {
    const keys = (role: string, value: AccessMe) =>
      visiblePages(workspaceFor(role)!, permissionsOf(value, role)).map((p) => p.key);
    expect(keys("quality_engineer", me())).toContain("functional");
    expect(keys("quality_engineer", me({ features: { functional_tests: false } }))).not.toContain("functional");
    expect(keys("quality_engineer", me({ memberships: [] }))).not.toContain("functional");
    for (const role of ["business_analyst", "project_member", "portfolio_owner", "organization_user", "reviewer", "qcoe_leader"]) {
      expect(keys(role, holding(role, ["requirements.read"]))).not.toContain("functional");
      expect(keys(role, holding(role, ["functional_tests.read"]))).toContain("functional");
    }
    expect(keys("qcoe_leader", holding("qcoe_leader", ["functional_tests.report"]))).toContain("functional");
  });

  it("shows the plan for review and runs nothing until it is confirmed", async () => {
    setCsrf("token");
    const calls = serve();
    render(<FunctionalTests me={me()} />);
    expect(screen.getByRole("button", { name: "Generate test plan" })).toHaveProperty("disabled", true);
    await screen.findByRole("option", { name: "Isolated test copy on this server" });
    expect(screen.getByText(/Planning spend \$0.0012 of \$1.00 allowed/)).toBeTruthy();
    await createPlan();
    const preview = await screen.findByRole("region", { name: "Plan for review" });
    expect(within(preview).getByText("The colleague registers")).toBeTruthy();
    expect(within(preview).getByText("Asked for")).toBeTruthy();
    expect(within(preview).getByText(/This run does not verify them/)).toBeTruthy();
    expect(within(preview).getByText(/2 requests · 1 retried · 100 tokens · about \$0.0012/)).toBeTruthy();
    expect(calls.find((c) => c.url === "/api/functional-tests/plans")).toMatchObject({
      method: "POST",
      csrf: "token",
      body: { instruction: "Check onboarding", environment_id: "isolated", project_id: "P1" },
    });
    expect(calls.some((c) => c.url.endsWith("/run"))).toBe(false);

    fireEvent.click(within(preview).getByRole("button", { name: /Start test/ }));
    const shown = await screen.findByRole("region", { name: "Multi-user onboarding" });
    expect(within(shown).getByRole("progressbar").getAttribute("aria-valuenow")).toBe("1");
    fireEvent.click(within(shown).getByRole("button", { name: /Stop test/ }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/functional-tests/runs/FTR-1/stop" && c.method === "POST")).toBe(true));
  });

  it("states why an instruction is blocked and offers no way to run it", async () => {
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
    expect(screen.queryByRole("button", { name: /Start test/ })).toBeNull();
  });

  it("picks up a run in progress and shows screenshots and traces when it finishes", async () => {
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
      evidence: [{ name: "01-a.png", bytes: 1 }, { name: "summary.json", bytes: 2 }, { name: "trace-colleague.zip", bytes: 2_097_152 }],
    });
    serve({ runs: [run(), finished], history: [entry()] });
    render(<FunctionalTests me={me()} />);
    const shown = await screen.findByRole("region", { name: "Multi-user onboarding" });
    expect(within(shown).queryByRole("img")).toBeNull();
    await waitFor(() => expect(within(shown).getByText(/Database checks: 1 of 1 passed/)).toBeTruthy(), { timeout: 4000 });
    expect(within(shown).getByRole("img").getAttribute("src")).toBe("/api/functional-tests/runs/FTR-1/evidence/01-a.png");
    expect(within(shown).getByRole("link", { name: "summary.json" }).getAttribute("href")).toBe(
      "/api/functional-tests/runs/FTR-1/evidence/summary.json",
    );
    expect(within(shown).getByRole("link", { name: "trace-colleague.zip" }).getAttribute("download")).toBe("trace-colleague.zip");
    expect(within(shown).getByText("2.0 MB")).toBeTruthy();
    expect(within(shown).queryByRole("button", { name: /Stop test/ })).toBeNull();
  });

  it("lists history by status, with the reason a refused instruction was blocked", async () => {
    serve({
      history: [
        entry({ status: "passed" }),
        entry({ id: "FTR-2", status: "cancelled", instruction: "Stopped one" }),
        entry({
          kind: "plan",
          id: "FTP-9",
          title: "Not planned",
          status: "blocked",
          instruction: "Refund something",
          summary: "No scenario covers refunds.",
          blocked: { reason: "unsupported", message: "No scenario covers refunds.", question: "", unsupported: ["refunds"] },
        }),
      ],
    });
    render(<FunctionalTests me={me()} />);
    const history = await screen.findByRole("region", { name: "Test execution history" });
    await within(history).findByText("Refund something");
    fireEvent.click(within(history).getByRole("button", { name: "Blocked" }));
    expect(within(history).queryByText("Stopped one")).toBeNull();
    fireEvent.click(within(within(history).getByRole("table")).getAllByRole("button")[0]);
    expect(within(history).getByText(/Not covered: refunds/)).toBeTruthy();
    fireEvent.click(within(history).getByRole("button", { name: "Failed" }));
    expect(within(history).getByText("No failed tests")).toBeTruthy();
  });

  it("lets a reviewer review a result but not plan or run one", async () => {
    setCsrf("token");
    const finished = run({ status: "failed", can_stop: false, can_review: true, summary: "Step failed." });
    const calls = serve({ runs: [finished], history: [entry({ status: "failed" })] });
    render(<FunctionalTests me={holding("reviewer", ["functional_tests.read", "functional_tests.review"])} />);
    const history = await screen.findByRole("region", { name: "Test execution history" });
    fireEvent.click(await within(history).findByRole("button", { name: /2026/ }));
    const shown = await screen.findByRole("region", { name: "Multi-user onboarding" });
    expect(screen.queryByLabelText("What should be tested?")).toBeNull();
    expect(screen.queryByRole("button", { name: /Start test|Stop test/ })).toBeNull();
    fireEvent.change(within(shown).getByLabelText("Decision"), { target: { value: "needs_attention" } });
    const record = within(shown).getByRole("button", { name: "Record review" });
    expect(record).toHaveProperty("disabled", true); // a comment says what needs attention
    fireEvent.change(within(shown).getByLabelText("Comment"), { target: { value: "Check step two." } });
    fireEvent.click(record);
    await waitFor(() =>
      expect(calls.find((c) => c.url.endsWith("/review"))).toMatchObject({
        csrf: "token",
        body: { decision: "needs_attention", comment: "Check step two." },
      }),
    );
    expect(calls.some((c) => c.url.endsWith("/config"))).toBe(false);
  });

  it("gives a report-only role outcomes and nothing that leads to evidence", async () => {
    const calls = serve();
    render(<FunctionalTests me={holding("qcoe_leader", ["functional_tests.report"])} />);
    const quality = await screen.findByRole("region", { name: "Quality report" });
    expect((await within(quality).findAllByText("75%")).length).toBe(2);
    expect(within(quality).getByText(/Registration grants nothing/)).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Test execution history" })).toBeNull();
    expect(screen.queryByLabelText("What should be tested?")).toBeNull();
    // The only link is the summary report, which carries no evidence.
    const links = screen.queryAllByRole("link").map((link) => link.getAttribute("href"));
    expect(links.every((href) => href!.endsWith("/report.pdf"))).toBe(true);
    expect(calls.map((c) => c.url)).toEqual(["/api/functional-tests/report"]);
  });
});
