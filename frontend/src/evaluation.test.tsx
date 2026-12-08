import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { QualityBox, Review, ScoreBox } from "./Review";
import { emptyContext } from "./Projects";
import { alignmentOf, type Evaluation, type RecordItem } from "./api";

// Review is project-scoped; tests use one synthetic project.
const project = { ...emptyContext, project_id: "p1" };


afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const evaluated: Evaluation = {
  evaluation_status: "evaluated",
  alignment_score: 72,
  alignment_band: "Mostly supported",
  alignment_reason: "The cited segment states the renewal obligation.",
  components: {
    source_grounding: 32,
    semantic_faithfulness: 25,
    specificity: 10,
    assumption_independence: 5,
  },
  assumptions: ["Assumption: the logo belongs in the header."],
  unsupported_claims: ["No source states a two second limit."],
  clarification_questions: ["Where should the logo be positioned?"],
  score_caps: ["Material unsupported claims or unverified quotations remain."],
  evaluated_at: new Date("2026-12-07T10:00:00Z").toISOString(),
  evaluator_model: "test-model",
  evaluation_version: 1,
  content_version: 2,
  error: null,
};

function record(over: Partial<RecordItem> = {}): RecordItem {
  return {
    requirement_id: "REQ-000001",
    project_id: "p1",
    session_id: "s",
    title: "Renew loans",
    category: "Functional",
    description: "Renew online.",
    status: "pending",
    version: 2,
    sequence: 3,
    session_number: 1,
    session_title: "Library Management System",
    approved_at: null,
    clarification_required: false,
    acceptance_criteria: [],
    clarification_notes: [],
    evaluation: evaluated,
    sources: [
      {
        segment_id: "s.1",
        filename: "sample",
        reference: { paragraph: 1 },
        original_text: "Renew a loan.",
      },
    ],
    ...over,
  };
}

function serve(rows: RecordItem[]) {
  const fetcher = vi.fn(async (path: string, options?: RequestInit) => {
    void options;
    if (path.includes("/catalog/")) return Response.json([]);
    if (path.includes("/reevaluation"))
      return Response.json({ ...rows[0], evaluation: evaluated });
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
      usage: {
        provider: "lmstudio",
        model: "test-model",
        input_tokens: 110,
        output_tokens: 70,
        total_tokens: 180,
        requests: 10,
        retries: 2,
        inference_seconds: 4.5,
        analysis_seconds: 9.25,
        tokens_available: true,
      },
    };
    return Response.json(path.startsWith("/api/analyses?") ? [session] : session);
  });
  vi.stubGlobal("fetch", fetcher);
  return fetcher;
}

it("shows the score, justification, assumptions and the review disclaimer", async () => {
  const fetcher = serve([record()]);
  render(<Review approved={false} sid="s" setSid={() => {}} context={project} onContext={() => {}} />);
  const panel = (await screen.findByRole("heading", { name: "Context alignment" }))
    .closest("aside")!;
  expect(within(panel).getByText("72")).toBeTruthy();
  expect(within(panel).getAllByText("Mostly supported").length).toBeGreaterThan(0);
  expect(within(panel).getByText(/Status · evaluated/)).toBeTruthy();
  expect(within(panel).getByText(/Content v2/)).toBeTruthy();
  expect(within(panel).getByText(/renewal obligation/)).toBeTruthy();
  expect(within(panel).getByText("AI assumptions")).toBeTruthy();
  expect(within(panel).getByText(/logo belongs in the header/)).toBeTruthy();
  expect(within(panel).getByText("Unsupported claims")).toBeTruthy();
  expect(within(panel).getByText(/two second limit/)).toBeTruthy();
  expect(within(panel).getByText("Clarification questions")).toBeTruthy();
  expect(within(panel).getByText(/Score limits applied/)).toBeTruthy();
  expect(within(panel).getByText(/source grounding/i)).toBeTruthy();
  expect(
    within(panel).getByText(/heuristic review aid, not a calibrated/),
  ).toBeTruthy();
  // The analysis summary reports provider metrics and evaluation coverage.
  expect(screen.getByText(/180 total tokens/)).toBeTruthy();
  expect(screen.getByText(/10 requests · 2 retries/)).toBeTruthy();
  expect(screen.getByText(/9.3s processing · 4.5s inference/)).toBeTruthy();
  expect(screen.getByText("Evaluated").closest("div")!.textContent).toBe("Evaluated1");

  fireEvent.click(screen.getByRole("button", { name: "Reevaluate" }));
  await waitFor(() =>
    expect(
      fetcher.mock.calls.some(([url]) =>
        String(url).endsWith("/REQ-000001/reevaluation?project_id=p1"),
      ),
    ).toBe(true),
  );
  const call = fetcher.mock.calls.find(([url]) =>
    String(url).includes("/reevaluation?project_id=p1"),
  )!;
  expect(JSON.parse(String(call[1]?.body))).toEqual({
    sequence: 3,
    version: 2,
    expected_status: "pending",
  });
});

it.each(["failed", "unavailable", "required"] as const)(
  "reports %s evaluations as not evaluated without a number",
  async (status) => {
    serve([
      record({
        evaluation: {
          ...evaluated,
          evaluation_status: status,
          alignment_score: null,
          alignment_band: null,
          alignment_reason: "",
          components: null,
          assumptions: [],
          unsupported_claims: [],
          clarification_questions: [],
          score_caps: [],
          evaluated_at: null,
          error: "Provider quota or rate limit reached.",
        },
      }),
    ]);
    render(<Review approved={false} sid="s" setSid={() => {}} context={project} onContext={() => {}} />);
    const panel = (await screen.findByRole("heading", { name: "Context alignment" }))
      .closest("aside")!;
    expect(within(panel).getAllByText("Not evaluated").length).toBeGreaterThan(0);
    expect(within(panel).getByText(/quota or rate limit/)).toBeTruthy();
    expect(within(panel).queryByText("72")).toBeNull();
    expect(within(panel).getAllByText("--").length).toBeGreaterThan(0);
  },
);

it("treats a legacy record without evaluation fields as not evaluated", async () => {
  serve([record({ evaluation: undefined })]);
  render(<Review approved={false} sid="s" setSid={() => {}} context={project} onContext={() => {}} />);
  const panel = (await screen.findByRole("heading", { name: "Context alignment" }))
    .closest("aside")!;
  expect(within(panel).getAllByText("Not evaluated").length).toBeGreaterThan(0);
  expect(within(panel).getByText(/Status · not evaluated/)).toBeTruthy();
  expect(
    within(panel).getByText(/No evaluation has been recorded/),
  ).toBeTruthy();
  expect(screen.getByRole("button", { name: "Reevaluate" })).toBeTruthy();
});

it("hides rewrite and reevaluate controls on approved requirements", async () => {
  serve([record({ status: "approved", approved_at: new Date().toISOString() })]);
  render(<Review approved sid="s" setSid={() => {}} context={project} onContext={() => {}} />);
  // Approved requirements are listed in a table; the detail opens read-only.
  fireEvent.click(await screen.findByRole("button", { name: "Renew loans" }));
  const drawer = screen.getByRole("dialog");
  await within(drawer).findByRole("heading", { name: "Context alignment" });
  expect(within(drawer).getAllByText("Frozen").length).toBeGreaterThan(0);
  for (const name of ["Rewrite", "Reevaluate", "Approve", "Reject"])
    expect(within(drawer).queryByRole("button", { name })).toBeNull();
  expect(within(drawer).getByRole("button", { name: "History" })).toBeTruthy();
  // The score stays visible on a frozen record, in the table and in the detail panel.
  expect(screen.getAllByText("72").length).toBe(2);
});

it("filters by alignment band and sorts the weakest requirements first", async () => {
  const rows = [
    record({
      requirement_id: "REQ-000001",
      project_id: "p1",
      title: "Strong record",
      evaluation: {
        ...evaluated,
        alignment_score: 95,
        alignment_band: "Strongly supported",
      },
    }),
    record({
      requirement_id: "REQ-000002",
      project_id: "p1",
      title: "Unclear record",
      evaluation: {
        ...evaluated,
        alignment_score: 55,
        alignment_band: "Requires clarification",
      },
    }),
    record({
      requirement_id: "REQ-000003",
      project_id: "p1",
      title: "Unscored record",
      evaluation: {
        ...evaluated,
        evaluation_status: "failed",
        alignment_score: null,
        alignment_band: null,
      },
    }),
  ];
  serve(rows);
  const { container } = render(
    <Review approved={false} sid="s" setSid={() => {}} context={project} onContext={() => {}} />,
  );
  await screen.findAllByText("Strong record");
  const titles = () =>
    Array.from(container.querySelectorAll(".rq-t")).map(
      (n) => n.textContent,
    );
  expect(titles()).toEqual([
    "Strong record",
    "Unclear record",
    "Unscored record",
  ]);

  fireEvent.change(screen.getByLabelText("Sort requirements"), {
    target: { value: "lowest" },
  });
  expect(titles()).toEqual([
    "Unscored record",
    "Unclear record",
    "Strong record",
  ]);
  fireEvent.change(screen.getByLabelText("Sort requirements"), {
    target: { value: "highest" },
  });
  expect(titles()).toEqual([
    "Strong record",
    "Unclear record",
    "Unscored record",
  ]);

  fireEvent.change(screen.getByLabelText("Alignment filter"), {
    target: { value: "Requires clarification" },
  });
  expect(titles()).toEqual(["Unclear record"]);
  fireEvent.change(screen.getByLabelText("Alignment filter"), {
    target: { value: "Not evaluated" },
  });
  expect(titles()).toEqual(["Unscored record"]);
  fireEvent.change(screen.getByLabelText("Alignment filter"), {
    target: { value: "Strongly supported" },
  });
  expect(titles()).toEqual(["Strong record"]);
});

it("hides scores belonging to an earlier content version", () => {
  expect(alignmentOf(record())).toBe(72);
  expect(alignmentOf(record({ version: 3 }))).toBeNull();
});

const q = {evaluation_status: "evaluated", quality_score: 85, classification: "Good",
  original_total: 85, components: {clarity: {points: 7, maximum: 15, reason: "Deadline unclear."}},
  score_caps: [], explanation: "Rubric total 85/100.", missing_information: [], ambiguities: [],
  testability_findings: [], recommendations: [], rubric_version: "1.0", template_version: "1.0",
  content_version: 1, evaluator_model: null, evaluator_provider: null, evaluated_at: null};

it("hides a stale quality score and shows a current rubric breakdown", () => {
  const {rerender} = render(<QualityBox item={record({quality_evaluation: q})} />);
  expect(screen.getByText("Stale")).toBeTruthy();
  expect(screen.queryByText(/85/)).toBeNull();
  rerender(<QualityBox item={record({quality_evaluation: {...q, content_version: 2}})} />);
  expect(screen.getByText("85 / 100 · Good")).toBeTruthy();
  expect(screen.getByText("Deadline unclear.")).toBeTruthy();
});

it("keeps an earlier result on screen and says the latest re-check failed", () => {
  const item = record({
    quality_evaluation: { ...q, content_version: 2, last_failure: "The provider is busy." },
    evaluation: { ...evaluated, last_failure: "The quota is exhausted." },
  });
  render(
    <>
      <QualityBox item={item} />
      <ScoreBox item={item} />
    </>,
  );
  expect(screen.getByText("85 / 100 · Good")).toBeTruthy();
  expect(screen.getByText("72")).toBeTruthy();
  const notes = screen.getAllByRole("status").map((node) => node.textContent);
  expect(notes[0]).toMatch(/did not complete.*The provider is busy\./);
  expect(notes[1]).toMatch(/did not complete.*The quota is exhausted\./);
});

it("marks an alignment score that predates whole-template checking", () => {
  const template = {} as NonNullable<RecordItem["template"]>;
  const note = /before the whole template was checked/;
  const { rerender } = render(<ScoreBox item={record({ template })} />);
  expect(screen.getByText(note)).toBeTruthy();
  rerender(<ScoreBox item={record({ template, evaluation: { ...evaluated, evaluation_version: 2 } })} />);
  expect(screen.queryByText(note)).toBeNull();
  rerender(<ScoreBox item={record()} />);
  expect(screen.queryByText(note)).toBeNull();
});
