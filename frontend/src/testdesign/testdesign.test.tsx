import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { setCsrf } from "../api";
import type { AccessMe } from "../access/model";
import { TestDesign } from "./TestDesign";
import { SectionsEditor } from "../TemplateTwo";
import type { Sections } from "../api";

afterEach(() => {
  cleanup();
  setCsrf(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const me = (permissions: string[], extra: Partial<AccessMe["capabilities"]["projects"][number]>[] = []) =>
  ({
    organization: { organization_id: "ORG-1", name: "Synthetic Organization" },
    capabilities: {
      organization: [],
      portfolios: [],
      projects: [{ project_id: "P1", name: "Project A1", portfolio_id: null, lifecycle_status: "active", unassigned: false, permissions }, ...extra],
    },
  }) as unknown as AccessMe;

function serve(routes: Record<string, () => Response>) {
  const calls: { url: string; method: string; body?: string }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, method: init?.method ?? "GET", body: init?.body as string | undefined });
      const hit = Object.keys(routes).find((k) => url.includes(k));
      return hit ? routes[hit]() : Response.json({ detail: "Not found." }, { status: 404 });
    }),
  );
  return calls;
}

const scenario = (over = {}) => ({
  scenario_id: "TS-000001", requirement_id: "REQ-000001", title: "Renewal succeeds", objective: "", kind: "functional",
  priority: "high", status: "draft", criterion_refs: ["AC-1"], version: 1, sequence: 3, ...over,
});

describe("test design pages", () => {
  it("applies the first approved requirement even when the form opened before the list arrived", async () => {
    let arrive: (r: Response) => void = () => {};
    const approved = new Promise<Response>((resolve) => (arrive = resolve));
    vi.stubGlobal("fetch", vi.fn(async (url: string) => (url.includes("/api/requirements") ? approved : Response.json([]))));
    render(<TestDesign me={me(["test_scenarios.read", "test_scenarios.edit", "requirements.read"])} panel="scenarios" held={new Set()} />);
    fireEvent.click(await screen.findByRole("button", { name: /New scenario/ }));
    arrive(Response.json([{ requirement_id: "REQ-000001", title: "Renew", template: { criteria: [{ ref: "AC-1", title: "Due date" }] } }]));
    expect(await screen.findByRole("checkbox", { name: /AC-1/ })).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Renewal" } });
    expect(screen.getByRole("button", { name: "Save" })).toHaveProperty("disabled", false);
  });

  it("offers authoring only with the edit permission and says generation is not built", async () => {
    serve({ "/api/test-design/scenarios": () => Response.json([scenario()]), "/api/requirements": () => Response.json([]) });
    render(<TestDesign me={me(["test_scenarios.read"])} panel="scenarios" held={new Set()} />);
    expect(await screen.findByText("Renewal succeeds")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /New scenario/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(screen.getByText(/with a model is planned and is not available/)).toBeTruthy();
  });

  it("shows approve and reject only to a holder of the approve permission", async () => {
    const row = scenario({ status: "in_review" });
    serve({ "/api/test-design/scenarios": () => Response.json([row]), "/api/requirements": () => Response.json([]) });
    const { unmount } = render(<TestDesign me={me(["test_scenarios.read", "test_scenarios.review"])} panel="scenarios" held={new Set()} />);
    await screen.findByText("Renewal succeeds");
    expect(screen.getByRole("button", { name: "Return" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    unmount();
    render(<TestDesign me={me(["test_scenarios.read", "test_scenarios.approve"])} panel="scenarios" held={new Set()} />);
    expect(await screen.findByRole("button", { name: "Approve" })).toBeTruthy();
  });

  it("requires a note to return an item and sends the version guard", async () => {
    const calls = serve({ "/api/test-design/scenarios": () => Response.json([scenario({ status: "in_review" })]), "/api/requirements": () => Response.json([]) });
    render(<TestDesign me={me(["test_scenarios.read", "test_scenarios.review"])} panel="scenarios" held={new Set()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Return" }));
    const dialog = await screen.findByRole("alertdialog");
    const confirm = within(dialog).getByRole("button", { name: "Return" }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
    fireEvent.change(within(dialog).getByLabelText(/Note/), { target: { value: "Cover the limit case" } });
    expect(confirm.disabled).toBe(false);
    fireEvent.click(confirm);
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.includes("/decision"))).toBe(true));
    const sent = JSON.parse(calls.find((c) => c.url.includes("/decision"))!.body!);
    expect(sent).toMatchObject({ decision: "return", note: "Cover the limit case", version: 1, sequence: 3 });
  });

  it("reports an access failure plainly instead of an empty list", async () => {
    serve({ "/api/test-design/scenarios": () => Response.json({ detail: "You do not have access to this project." }, { status: 403 }) });
    render(<TestDesign me={me(["test_scenarios.read"])} panel="scenarios" held={new Set()} />);
    expect(await screen.findByText(/do not have access/)).toBeTruthy();
    expect(screen.queryByText("Nothing here yet")).toBeNull();
  });

  it("lists only the projects granting the page's permission", () => {
    serve({ "/api/test-design/coverage": () => new Response("{}", { status: 500 }) });
    render(
      <TestDesign
        me={me(["test_scenarios.read"], [{ project_id: "P2", name: "Project Hidden", permissions: ["requirements.read"] }])}
        panel="scenarios"
        held={new Set()}
      />,
    );
    expect(screen.getByRole("option", { name: "Project A1" })).toBeTruthy();
    expect(screen.queryByRole("option", { name: "Project Hidden" })).toBeNull();
  });

  it("computes coverage figures from the server and lists gaps", async () => {
    serve({
      "/api/test-design/coverage": () =>
        Response.json({
          requirements: 2, criteria: 4, scenarios: 2, cases: 2, covered_by_case: 0.5, covered_by_approved_case: 0.25,
          without_template: ["REQ-000009"], uncovered: [{ requirement_id: "REQ-000001", criterion: "AC-2" }],
          basis: "Computed from approved requirements and current test cases.",
        }),
    });
    render(<TestDesign me={me(["coverage.read"])} panel="coverage" held={new Set()} />);
    expect(await screen.findByText("50%")).toBeTruthy();
    expect(screen.getByText("25%")).toBeTruthy();
    expect(screen.getByText("REQ-000001 · AC-2")).toBeTruthy();
    expect(screen.getByText(/predate the standardized template/)).toBeTruthy();
  });

  it("offers the CSV export only with the export permission", async () => {
    const trace = [{ requirement_id: "REQ-000001", title: "Renew", version: 2, has_template: true, scenario_count: 1, case_count: 1,
      criteria: [{ ref: "AC-1", title: "Shows date", scenarios: [{ id: "TS-000001", status: "approved" }], cases: [{ id: "TC-000001", status: "approved" }], has_case: true, has_approved_case: true }] }];
    serve({ "/api/test-design/traceability": () => Response.json(trace) });
    const { unmount } = render(<TestDesign me={me(["traceability.read"])} panel="trace" held={new Set()} />);
    expect(await screen.findByText("TC-000001")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Export CSV/ })).toBeNull();
    unmount();
    render(<TestDesign me={me(["traceability.read", "reports.export"])} panel="trace" held={new Set()} />);
    expect(await screen.findByRole("button", { name: /Export CSV/ })).toBeTruthy();
  });
});

describe("template 2.0 sections editor", () => {
  const blank = (): Sections => {
    const e = { value: "", state: "tbd" as const, note: "" };
    return {
      sections_version: "2.0", rules: [], exceptions: [], nfrs: [],
      data: { data_fields: e, data_source: e, integration: e, roles_permissions: e, sensitive_data: e, audit_trail: e },
      open_items: [], qa: { test_data: e, test_environment: e, automation: e, definition_of_done: e, test_types: [] }, sign_offs: [],
    };
  };

  it("keeps blank fields unknown and records written ones as stated", () => {
    const onChange = vi.fn();
    render(<SectionsEditor value={blank()} onChange={onChange} criterionRefs={["AC-1"]} />);
    fireEvent.change(screen.getByLabelText("Data source / destination"), { target: { value: "Loan ledger" } });
    const next = onChange.mock.calls[0][0] as Sections;
    expect(next.data.data_source).toMatchObject({ value: "Loan ledger", state: "stated" });
    expect(next.data.data_fields.state).toBe("tbd");
  });

  it("stores a non-functional category only once it is filled in", () => {
    const onChange = vi.fn();
    render(<SectionsEditor value={blank()} onChange={onChange} criterionRefs={[]} />);
    fireEvent.change(screen.getByLabelText("Performance applicable"), { target: { value: "yes" } });
    expect((onChange.mock.calls[0][0] as Sections).nfrs).toEqual([
      { category: "Performance", target: "", measurement: "", applicable: "yes", rationale: "" },
    ]);
  });

  it("says a sign-off record does not approve the requirement", () => {
    render(<SectionsEditor value={blank()} onChange={() => {}} criterionRefs={[]} />);
    expect(screen.getByText(/does not approve the requirement/)).toBeTruthy();
  });
});
