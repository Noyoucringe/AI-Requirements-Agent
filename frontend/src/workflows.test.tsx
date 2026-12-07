import { afterEach, expect, it, vi } from "vitest";
import { useState } from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Generate } from "./Generate";
import { Review } from "./Review";
import { emptyContext, type Context } from "./Projects";

// Review is project-scoped; tests use one synthetic project.
const project = { ...emptyContext, project_id: "p1" };
import type { Prefs, RecordItem } from "./api";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const prefs = {
  max_files: 2,
  max_file_mb: 1,
  max_total_mb: 2,
  provider_label: "Groq",
  model: "openai/gpt-oss-120b",
  configured: true,
  local: false,
} as Prefs;

function Harness({
  initial = emptyContext,
  onReview = () => {},
  p = prefs,
}: {
  initial?: Context;
  onReview?: (id: string) => void;
  p?: Prefs | null;
}) {
  const [ctx, setCtx] = useState(initial);
  return <Generate prefs={p} context={ctx} onContext={setCtx} onReview={onReview} />;
}

const catalog = (url: string) =>
  url.includes("/catalog/")
    ? Response.json([
        { project_id: "p", feature_id: "f", release_id: "r", name: "Selected", description: "" },
      ])
    : null;

it("validates uploads against server limits, detects kinds and removes sources", () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => catalog(url) ?? Response.json([])));
  const { container } = render(<Harness />);
  const submit = screen.getByRole("button", { name: "Generate Requirements" });
  expect((submit as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText("Up to 2 files · 1 MB each · 2 MB total")).toBeTruthy();
  const file = container.querySelector("input[type=file]")!;
  fireEvent.change(file, { target: { files: [new File(["x"], "notes.txt")] } });
  expect(screen.getByRole("alert").textContent).toMatch(/not a supported format/);
  fireEvent.change(file, {
    target: { files: [new File([new Uint8Array(1048577)], "huge.docx")] },
  });
  expect(screen.getByRole("alert").textContent).toMatch(/1 MB per-file limit/);
  fireEvent.change(file, {
    target: { files: [new File(["a"], "a.docx"), new File(["b"], "b.xlsx"), new File(["c"], "c.mp3")] },
  });
  expect(screen.getByRole("alert").textContent).toMatch(/up to 2 files/);
  fireEvent.change(file, {
    target: { files: [new File(["document"], "meeting.docx"), new File(["v"], "call.webm")] },
  });
  const list = screen.getByRole("list", { name: "Uploaded sources" });
  expect(within(list).getByText("Word · 8 B")).toBeTruthy();
  expect(within(list).getByText("Audio · 1 B")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Source type for call.webm"), {
    target: { value: "Video" },
  });
  expect(within(list).getByText("Video · 1 B")).toBeTruthy();
  fireEvent.change(screen.getByRole("textbox", { name: "Text context" }), {
    target: { value: "Renew loans online." },
  });
  expect(screen.getByRole("button", { name: "Remove text" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Remove meeting.docx" }));
  expect(screen.queryByText("meeting.docx")).toBeNull();
  // Generation stays disabled until a project, feature and release are selected.
  expect((submit as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText(/Select a project, feature and release/)).toBeTruthy();
});

it("sends one multipart session with notes and exposes backend failures", async () => {
  const fetcher = vi.fn(async (url: string, init?: RequestInit) => {
    void init;
    return catalog(url) ?? Response.json({ detail: "Local queue is full." }, { status: 429 });
  });
  vi.stubGlobal("fetch", fetcher);
  const { container } = render(<Harness />);
  fireEvent.change(screen.getByRole("textbox", { name: "Text context" }), {
    target: { value: "Track overdue loans." },
  });
  fireEvent.change(screen.getByRole("textbox", { name: "Additional stakeholder notes" }), {
    target: { value: "Librarians approve waivers." },
  });
  fireEvent.change(container.querySelector("input[type=file]")!, {
    target: { files: [new File(["document"], "meeting.docx")] },
  });
  await screen.findAllByRole("option", { name: "Selected" });
  fireEvent.change(screen.getByLabelText("Select Project"), { target: { value: "p" } });
  fireEvent.change(screen.getByLabelText("Select Feature"), { target: { value: "f" } });
  fireEvent.change(screen.getByLabelText("Select Release"), { target: { value: "r" } });
  fireEvent.click(screen.getByRole("button", { name: "Generate Requirements" }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/queue is full/);
  const call = fetcher.mock.calls.find(([url]) => url === "/api/analyses")!;
  const form = call[1]!.body as FormData;
  expect(form.get("project_id")).toBe("p");
  expect(form.getAll("kinds")).toEqual(["word"]);
  expect(form.get("context")).toBe(
    "Track overdue loans.\n\nAdditional stakeholder notes:\nLibrarians approve waivers.",
  );
});

it("follows real backend stages and lists clarifications after completion", async () => {
  const states = [
    { status: "processing", stage: "Extracting meeting.docx" },
    { status: "processing", stage: "Consolidating requirements" },
    { status: "completed", stage: "Ready for review", count: 1, summary: "Lending" },
  ];
  const base = {
    session_id: "s1",
    session_title: "Library",
    created_at: new Date().toISOString(),
    source_count: 1,
    count: 0,
    summary: "",
  };
  const onReview = vi.fn();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const c = catalog(url);
      if (c) return c;
      if (url === "/api/analyses") return Response.json({ ...base, status: "queued", stage: "Queued" });
      if (url.startsWith("/api/requirements"))
        return Response.json([
          {
            requirement_id: "REQ-000009",
            project_id: "p1",
            title: "Waive fines",
            clarification_notes: ["Who can waive fines?"],
            evaluation: { clarification_questions: [] },
          },
        ]);
      return Response.json({ ...base, ...(states.shift() ?? states[0]) });
    }),
  );
  const { container } = render(
    <Harness initial={{ project_id: "p", feature_id: "f", release_id: "r" }} onReview={onReview} />,
  );
  fireEvent.change(container.querySelector("input[type=file]")!, {
    target: { files: [new File(["document"], "meeting.docx")] },
  });
  fireEvent.click(screen.getByRole("button", { name: "Generate Requirements" }));
  expect(await screen.findByText("Processing analysis")).toBeTruthy();
  expect(screen.getByRole("progressbar", { name: "Analysis in progress" })).toBeTruthy();
  await screen.findByText("meeting.docx", {}, { timeout: 3000 });
  const done = await screen.findByRole("button", { name: "Review requirements" }, { timeout: 4000 });
  expect(screen.getByText("Analysis complete")).toBeTruthy();
  expect(await screen.findByText("Who can waive fines?")).toBeTruthy();
  // No fabricated percentage or estimate is shown.
  expect(container.textContent).not.toMatch(/\d+%/);
  fireEvent.click(done);
  expect(onReview).toHaveBeenCalledWith("s1");
}, 10000);

it.each([false, true])("renders frozen controls when approved=%s", async (approved) => {
  const row: RecordItem = {
    requirement_id: "REQ-000001",
    project_id: "p1",
    session_id: "s",
    title: "Renew loans",
    category: "Functional",
    description: "Renew online.",
    status: approved ? "approved" : "pending",
    version: 1,
    sequence: 1,
    session_number: 1,
    session_title: "Library Management System",
    approved_at: null,
    clarification_required: false,
    acceptance_criteria: [],
    clarification_notes: [],
    sources: [
      {
        segment_id: "s.1",
        filename: "sample",
        reference: { paragraph: 1 },
        original_text: "Renew a loan.",
      },
    ],
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) => {
      if (path.includes("/catalog/")) return Response.json([]);
      if (path.includes("/decision?"))
        return Response.json({ detail: "Another reviewer changed this record." }, { status: 409 });
      if (path.includes("/requirements?")) return Response.json([row]);
      const s = {
        session_id: "s",
        session_title: "Library Management System",
        count: 1,
        status: "completed",
        summary: "Lending",
        sources: [],
        created_at: new Date().toISOString(),
        source_count: 1,
      };
      return Response.json(path.startsWith("/api/analyses?") ? [s] : s);
    }),
  );
  render(
    <Review approved={false} sid="s" setSid={() => {}} context={project} onContext={() => {}} />,
  );
  await screen.findByRole("button", { name: "History" });
  if (approved) {
    expect(screen.queryByRole("button", { name: "Rewrite" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reevaluate" })).toBeNull();
    expect(screen.getByText("Frozen")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Reject" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Approve" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("REQ-000001")).toBeTruthy();
    return;
  }
  fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
  await waitFor(() => expect(screen.getByRole("alert").textContent).toMatch(/Another reviewer/));
  expect(
    screen.getByRole("option", { name: /Library Management System · 1 source · Completed/ }),
  ).toBeTruthy();
  expect(screen.getByText("REQ-000001")).toBeTruthy();
  expect(screen.getByText("Renew a loan.")).toBeTruthy();
  expect((screen.getByRole("button", { name: "Approve" }) as HTMLButtonElement).disabled).toBe(false);
});

it("confirms before deleting a requirement and never uses window.confirm", async () => {
  const confirm = vi.spyOn(window, "confirm");
  const calls: string[] = [];
  const row = {
    requirement_id: "REQ-000002",
    project_id: "p1",
    session_id: "s",
    title: "Reserve books",
    category: "Functional",
    description: "Reserve.",
    status: "pending",
    version: 1,
    sequence: 1,
    acceptance_criteria: [],
    clarification_notes: [],
    sources: [],
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string, init?: RequestInit) => {
      calls.push((init?.method ?? "GET") + " " + path);
      if (path.includes("/catalog/")) return Response.json([]);
      if (path.startsWith("/api/analyses?")) return Response.json([{ session_id: "s", status: "completed", source_count: 1, created_at: new Date().toISOString() }]);
      if (path.includes("/requirements?")) return Response.json(init?.method ? [] : [row]);
      return Response.json({ status: "deleted" });
    }),
  );
  render(<Review approved={false} sid="" setSid={() => {}} context={project} onContext={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "Delete REQ-000002" }));
  const dialog = screen.getByRole("alertdialog", { name: "Delete requirement?" });
  expect(dialog.textContent).toMatch(/cannot be undone/);
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
  expect(calls.some((c) => c.startsWith("DELETE"))).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Delete REQ-000002" }));
  fireEvent.click(screen.getByRole("button", { name: "Delete permanently" }));
  await waitFor(() => expect(calls).toContain("DELETE /api/requirements/REQ-000002?project_id=p1"));
  expect(confirm).not.toHaveBeenCalled();
});
