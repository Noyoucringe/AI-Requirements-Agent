import { afterEach, expect, it, vi } from "vitest";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { Generate } from "./Generate";
import { Review } from "./Review";
import type { RecordItem } from "./api";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
it("queues text alongside files, validates extensions and removes sources", () => {
  const { container } = render(<Generate prefs={null} onReview={() => {}} />);
  const submit = screen.getByRole("button", { name: "Generate Requirements" });
  expect((submit as HTMLButtonElement).disabled).toBe(true);
  const file = container.querySelector("input[type=file]")!;
  fireEvent.change(file, { target: { files: [new File(["x"], "bad.csv")] } });
  expect(screen.getByRole("alert").textContent).toMatch(/supported/);
  fireEvent.change(file, {
    target: { files: [new File(["document"], "meeting.docx")] },
  });
  fireEvent.click(
    screen.getByRole("button", { name: "Additional text context" }),
  );
  fireEvent.change(
    screen.getByRole("textbox", { name: "Additional text context" }),
    { target: { value: "Renew loans online." } },
  );
  expect(screen.getByText("meeting.docx")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Remove text" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Remove meeting.docx" }));
  expect(screen.queryByText("meeting.docx")).toBeNull();
  expect((submit as HTMLButtonElement).disabled).toBe(true);
});
it("sends one multipart session and exposes backend failures", async () => {
  const fetcher = vi.fn(async (url:string)=>{
    if(url.includes("/catalog/"))return Response.json([{project_id:"p",feature_id:"f",release_id:"r",name:"Selected"}]);
    return Response.json({detail:"Local queue is full."},{status:429});
  });
  vi.stubGlobal("fetch", fetcher);
  render(<Generate prefs={null} onReview={() => {}} />);
  fireEvent.click(screen.getByRole("button", { name: "Text" }));
  fireEvent.change(screen.getByRole("textbox"), {
    target: { value: "Track overdue loans." },
  });
  await screen.findAllByRole("option",{name:"Selected"});
  fireEvent.change(screen.getByLabelText("Select Project"),{target:{value:"p"}});
  fireEvent.change(screen.getByLabelText("Select Feature"),{target:{value:"f"}});
  fireEvent.change(screen.getByLabelText("Select Release"),{target:{value:"r"}});
  fireEvent.click(
    screen.getByRole("button", { name: "Generate Requirements" }),
  );
  expect((await screen.findByRole("alert")).textContent).toMatch(
    /queue is full/,
  );
  expect(fetcher.mock.calls.some(([url])=>url==="/api/analyses")).toBe(true);
});
it.each([false,true])("renders frozen controls when approved=%s", async (approved) => {
  const row: RecordItem = {
    requirement_id: "REQ-000001",
    session_id: "s",
    title: "Renew loans",
    category: "Functional",
    description: "Renew online.",
    status: approved ? "approved" : "pending",
    version: 1,
    sequence: 1,
    session_number: 1,
    session_title:"Library Management System",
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
      if(path.includes("/catalog/"))return Response.json([]);
      if (path.endsWith("decision"))
        return Response.json(
          { detail: "Another reviewer changed this record." },
          { status: 409 },
        );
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
  render(<Review approved={false} sid="s" setSid={() => {}} />);
  await screen.findByRole("button", {name:"History"});
  if(approved){
    expect(screen.queryByRole("button",{name:"Rewrite"})).toBeNull();
    expect(screen.getByText("Frozen")).toBeTruthy();
    expect((screen.getByRole("button",{name:"Reject"}) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("REQ-000001")).toBeTruthy();
    return;
  }
  fireEvent.click(await screen.findByRole("button", { name: "Approve" }));
  await waitFor(() =>
    expect(screen.getByRole("alert").textContent).toMatch(/Another reviewer/),
  );
  expect(screen.getByRole("option", {name:/Library Management System · 1 source · Completed/})).toBeTruthy();
  expect(screen.getByText("REQ-000001")).toBeTruthy();
  expect(screen.getByText("Renew a loan.")).toBeTruthy();
  expect(
    (
      screen.getByRole("button", {
        name: "Approve",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(false);
});
