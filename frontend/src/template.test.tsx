import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Review } from "./Review";
import { emptyContext } from "./Projects";
import { entryLabel, storySentence, type RecordItem, type Template } from "./api";

const project = { ...emptyContext, project_id: "p1" };

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const entry = (value: string, state: Template["metadata"]["product"]["state"], note = "") => ({
  value,
  state,
  note,
});

const template = (): Template => ({
  template_version: "1.0",
  metadata: {
    product: entry("Library Management System", "stated"),
    module: entry("Lending", "stated"),
    requirement_type: entry("Functional", "inferred"),
    priority: "TBD",
    priority_note: "",
    business_owner: entry("", "tbd", "Who owns lending policy?"),
    business_analyst: entry("", "not_applicable", "No analyst is assigned to this intake."),
    author: entry("", "tbd", "Who authored the requirement?"),
    source_reference: entry("Lending workshop", "stated"),
    dependencies: ["Member accounts exist"],
  },
  business: {
    background: entry("", "tbd", "What prompted online renewal?"),
    objective: entry("Let members renew without visiting a branch.", "stated"),
    in_scope: ["Online renewal of an active loan"],
    out_of_scope: [],
    personas: ["Library member"],
    assumptions: [],
    constraints: ["Renewals only during opening hours"],
  },
  story: {
    as_a: entry("library member", "stated"),
    i_want_to: entry("renew a borrowed book online", "stated"),
    so_that: entry("I keep it without visiting a branch", "inferred"),
    trigger: entry("", "tbd", "What starts the renewal?"),
    preconditions: ["The member has an active loan"],
    postconditions: ["The loan carries a new due date"],
  },
  functional: [
    { ref: "FR-1", behaviour: "The system renews an active loan.", priority: "TBD", notes: "", sources: [] },
  ],
  workflow: [
    {
      step: 1,
      actor_action: "The member selects renew.",
      system_response: "The system shows the new due date.",
      next_step: "",
    },
  ],
  criteria: [
    {
      ref: "AC-1",
      title: "Renewal shows the new due date",
      given: "a member has an active loan",
      when: "the member renews it",
      then: "the new due date is shown",
      sources: [],
      provenance: "source_stated",
      clarification: "",
    },
    {
      ref: "AC-2",
      title: "Renewal is refused past the limit",
      given: "the renewal limit is reached",
      when: "the member renews it",
      then: "the system explains the refusal",
      sources: [],
      provenance: "suggested",
      clarification: "No source states a renewal limit.",
    },
  ],
  clarifications: {
    notes: [],
    missing_information: ["The renewal limit"],
    ambiguities: [],
    unsupported_claims: [],
    questions: ["Who owns lending policy?"],
    assumption_status: "unvalidated",
    owner: entry("", "tbd", "Who answers these questions?"),
  },
});

function record(over: Partial<RecordItem> = {}): RecordItem {
  return {
    requirement_id: "REQ-000001",
    project_id: "p1",
    session_id: "s",
    title: "Renew borrowed books",
    description: "Members can renew books online.",
    status: "pending",
    version: 1,
    sequence: 1,
    session_number: 1,
    session_title: "Library Management System",
    approved_at: null,
    clarification_required: false,
    acceptance_criteria: [{ description: "Given a loan, then a new due date", origin: "explicit" }],
    clarification_notes: ["Missing: The renewal limit"],
    template: template(),
    sources: [
      {
        segment_id: "s.1",
        filename: "workshop",
        reference: { paragraph: 1 },
        original_text: "Members must renew borrowed books online.",
      },
    ],
    ...over,
  };
}

function serve(rows: RecordItem[], saved?: RecordItem) {
  const fetcher = vi.fn(async (path: string, options?: RequestInit) => {
    if (path.includes("/catalog/")) return Response.json([]);
    if (path.includes("/revision"))
      return Response.json({ body: String(options?.body ?? ""), ...(saved ?? rows[0]) });
    if (path.includes("/requirements?")) return Response.json(rows);
    const session = {
      session_id: "s",
      session_title: "Library Management System",
      count: rows.length,
      status: "completed",
      summary: "Lending",
      sources: [],
      created_at: new Date().toISOString(),
      source_count: 1,
    };
    return Response.json(path.startsWith("/api/analyses?") ? [session] : session);
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

it("renders the twelve standardized sections with their missing-information states", async () => {
  serve([record()]);
  render(<Review approved={false} sid="s" setSid={() => {}} context={project} onContext={() => {}} />);
  for (const title of [
    "Identification and metadata",
    "Business context",
    "User story",
    "Preconditions and postconditions",
    "Functional requirements",
    "Workflow steps",
    "Acceptance criteria",
    "Dependencies and constraints",
    "Clarifications and open questions",
    "Source evidence and traceability",
    "Alignment assessment",
    "Revision history",
  ]) {
    expect(await screen.findByText(title)).toBeTruthy();
  }
  // Unknown fields read as TBD or N/A and carry the question or the reason, never a guess.
  const owner = (await screen.findByText("Business owner")).closest("div")!;
  // The value reads TBD and the state chip says so too.
  expect(within(owner).getAllByText("TBD").length).toBe(2);
  expect(within(owner).getByText("Who owns lending policy?")).toBeTruthy();
  const analyst = screen.getByText("Business analyst").closest("div")!;
  expect(within(analyst).getAllByText("N/A").length).toBe(2);
  expect(within(analyst).getByText(/No analyst is assigned/)).toBeTruthy();
  // Provenance is distinguishable: a source-stated criterion from a suggested one.
  expect(screen.getAllByText("Source stated").length).toBeGreaterThan(0);
  expect(screen.getAllByText("Suggested").length).toBeGreaterThan(0);
  expect(screen.getAllByText("Inferred").length).toBeGreaterThan(0);
  expect(screen.getByText(/As a library member, I want to renew a borrowed book online/)).toBeTruthy();
  expect(screen.getByText(/Template version 1.0/)).toBeTruthy();
  expect(screen.getByText("The system renews an active loan.")).toBeTruthy();
  expect(screen.getByText("The system shows the new due date.")).toBeTruthy();
  expect(screen.getByText("a member has an active loan")).toBeTruthy();
  expect(screen.getByText("Member accounts exist")).toBeTruthy();
  expect(screen.getByText("Renewals only during opening hours")).toBeTruthy();
  expect(screen.getByText(/Members must renew borrowed books online/)).toBeTruthy();
});

it("reports a legacy requirement's template sections as unrecorded", async () => {
  serve([record({ template: null })]);
  render(<Review approved={false} sid="s" setSid={() => {}} context={project} onContext={() => {}} />);
  expect(await screen.findByText(/standardized template sections are unrecorded/)).toBeTruthy();
  // Its original content is still shown.
  expect(screen.getByText(/Given a loan, then a new due date/)).toBeTruthy();
  expect(screen.getByText("Missing: The renewal limit")).toBeTruthy();
  expect(screen.queryByText("Business context")).toBeNull();
});

it("edits the template of a pending requirement and sends it as the revision", async () => {
  const fetcher = serve([record()]);
  render(<Review approved={false} sid="s" setSid={() => {}} context={project} onContext={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: /Rewrite/ }));
  const owner = await screen.findByLabelText("Business owner");
  fireEvent.change(owner, { target: { value: "Head of Lending" } });
  fireEvent.change(screen.getByLabelText("Business owner state"), { target: { value: "stated" } });
  fireEvent.change(screen.getByLabelText("Provenance 2"), { target: { value: "source_stated" } });
  fireEvent.click(screen.getByRole("button", { name: "Save Revision" }));
  await waitFor(() => expect(fetcher.mock.calls.some((c) => String(c[0]).includes("/revision"))).toBe(true));
  const call = fetcher.mock.calls.find((c) => String(c[0]).includes("/revision"))!;
  const sent = JSON.parse(String((call[1] as RequestInit).body));
  // The answer replaces the open question.
  expect(sent.content.template.metadata.business_owner).toEqual({
    value: "Head of Lending",
    state: "stated",
    note: "",
  });
  expect(sent.content.template.criteria[1].provenance).toBe("source_stated");
  // The guard and the server-controlled template version travel unchanged.
  expect(sent.version).toBe(1);
  expect(sent.content.template.template_version).toBe("1.0");
}, 30000);

it("keeps states, step numbers and references truthful while editing", async () => {
  const t = template();
  t.workflow = [1, 2, 3].map((step) => ({
    step,
    actor_action: "Action " + step,
    system_response: "",
    next_step: step < 3 ? String(step + 1) : "End",
  }));
  const fetcher = serve([record({ template: t })]);
  render(<Review approved={false} sid="s" setSid={() => {}} context={project} onContext={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: /Rewrite/ }));
  // Typing an answer marks it inferred; choosing N/A clears the value for a reason.
  fireEvent.change(await screen.findByLabelText("Author"), { target: { value: "A. Writer" } });
  expect((screen.getByLabelText("Author state") as HTMLSelectElement).value).toBe("inferred");
  fireEvent.change(screen.getByLabelText("Module state"), { target: { value: "not_applicable" } });
  expect((screen.getByLabelText("Module") as HTMLInputElement).value).toBe("");
  expect((screen.getByLabelText("Module note") as HTMLInputElement).value).toBe("");
  fireEvent.change(screen.getByLabelText("Module note"), { target: { value: "Single module." } });
  // Removing a step leaves the other numbers alone; new rows take unused references.
  fireEvent.click(screen.getByRole("button", { name: "Remove step 1" }));
  fireEvent.click(screen.getByRole("button", { name: "Add step" }));
  fireEvent.change(screen.getByLabelText("Actor action 3"), { target: { value: "Action 4" } });
  fireEvent.click(screen.getByRole("button", { name: "Remove criterion 2" }));
  fireEvent.click(screen.getByRole("button", { name: "Add criterion" }));
  fireEvent.change(screen.getByLabelText("Given 2"), { target: { value: "a new case" } });
  fireEvent.click(screen.getByRole("button", { name: "Save Revision" }));
  await waitFor(() => expect(fetcher.mock.calls.some((c) => String(c[0]).includes("/revision"))).toBe(true));
  const call = fetcher.mock.calls.find((c) => String(c[0]).includes("/revision"))!;
  const sent = JSON.parse(String((call[1] as RequestInit).body)).content.template;
  expect(sent.metadata.author).toEqual({ value: "A. Writer", state: "inferred", note: "" });
  expect(sent.metadata.module).toEqual({ value: "", state: "not_applicable", note: "Single module." });
  expect(sent.workflow.map((w: { step: number }) => w.step)).toEqual([2, 3, 4]);
  expect(sent.workflow[0].next_step).toBe("3");
  expect(sent.criteria.map((c: { ref: string }) => c.ref)).toEqual(["AC-1", "AC-3"]);
}, 20_000); // many edits in one form; close to the 5 s default on a busy machine

it("shows the template snapshot and its version in the revision history", async () => {
  const row = record();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) => {
      if (path.includes("/history"))
        return Response.json([
          { sequence: 1, version: 1, action: "extracted", at: new Date().toISOString(), content: row },
        ]);
      if (path.includes("/catalog/")) return Response.json([]);
      if (path.includes("/requirements?")) return Response.json([row]);
      const session = {
        session_id: "s",
        session_title: "Library Management System",
        count: 1,
        status: "completed",
        summary: "Lending",
        sources: [],
        created_at: new Date().toISOString(),
        source_count: 1,
      };
      return Response.json(path.startsWith("/api/analyses?") ? [session] : session);
    }),
  );
  render(<Review approved={false} sid="s" setSid={() => {}} context={project} onContext={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "Open revision history" }));
  const drawer = await screen.findByRole("dialog", { name: "Revision history" });
  expect(await within(drawer).findByText("Template version 1.0")).toBeTruthy();
  expect(within(drawer).getByText("Member accounts exist")).toBeTruthy();
});

it("renders field labels and the story sentence from the template alone", () => {
  const t = template();
  expect(entryLabel(t.metadata.product)).toBe("Library Management System");
  expect(entryLabel(t.metadata.business_owner)).toBe("TBD");
  expect(entryLabel(t.metadata.business_analyst)).toBe("N/A");
  expect(storySentence(t.story)).toBe(
    "As a library member, I want to renew a borrowed book online, so that I keep it without visiting a branch.",
  );
  expect(storySentence({ ...t.story, as_a: entry("", "tbd"), i_want_to: entry("", "tbd"), so_that: entry("", "tbd") })).toBe("");
});

it("offers the upgrade only to a 1.0 requirement, sends the version guard, and shows the checklist", async () => {
  const fetcher = serve([record()]);
  const base = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path: string, options?: RequestInit) => {
    if (path.includes("/checklist"))
      return Response.json({
        available: true,
        reason: "",
        items: [{ key: "story", text: "Story is complete", state: "unknown", basis: "A person has to judge this." }],
      });
    if (path.includes("/upgrade")) return Response.json({ ok: true });
    return base(path, options);
  });
  render(<Review approved={false} sid="s" setSid={() => {}} context={project} onContext={() => {}} />);
  expect(await screen.findByText("Story is complete")).toBeTruthy();
  expect(screen.getByText(/This one is version 1.0 and is unchanged/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Upgrade to template 2.0" }));
  const dialog = await screen.findByRole("alertdialog");
  fireEvent.click(within(dialog).getByRole("button", { name: "Upgrade" }));
  await waitFor(() => expect(fetcher.mock.calls.some((c) => String(c[0]).includes("/upgrade"))).toBe(true));
  const call = fetcher.mock.calls.find((c) => String(c[0]).includes("/upgrade"))!;
  expect(JSON.parse(String((call[1] as RequestInit).body))).toMatchObject({ sequence: 1, version: 1, expected_status: "pending" });
});

it("hides the upgrade action for an upgraded or approved requirement", async () => {
  const blank = { value: "", state: "tbd" as const, note: "" };
  const sections = {
    sections_version: "2.0", rules: [], exceptions: [], nfrs: [],
    data: { data_fields: blank, data_source: blank, integration: blank, roles_permissions: blank, sensitive_data: blank, audit_trail: blank },
    open_items: [], qa: { test_data: blank, test_environment: blank, automation: blank, definition_of_done: blank, test_types: [] }, sign_offs: [],
  };
  const fetcher = serve([record({ sections })]);
  const base = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (path: string, options?: RequestInit) =>
    path.includes("/checklist") ? Response.json({ available: true, reason: "", items: [] }) : base(path, options),
  );
  render(<Review approved={false} sid="s" setSid={() => {}} context={project} onContext={() => {}} />);
  expect(await screen.findByTestId("template-two")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Upgrade to template 2.0" })).toBeNull();
});
