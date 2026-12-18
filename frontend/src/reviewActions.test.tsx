import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { canOffer, type Can } from "./access/model";
import type { RecordItem } from "./api";
import { emptyContext } from "./Projects";
import { Review } from "./Review";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

// What the server enforces for a requirement (backend/app/main.py): deciding is a separate authority
// for each outcome, and deleting needs its own. A Business Analyst holds rewrite and reevaluate only.
const ANALYST = new Set(["requirements.read", "requirements.edit", "requirements.rewrite", "requirements.reevaluate"]);
const REVIEWER = new Set([...ANALYST, "requirements.approve", "requirements.reject", "requirements.delete"]);
const project = { ...emptyContext, project_id: "p1" };

const row: RecordItem = {
  requirement_id: "REQ-000001", project_id: "p1", session_id: "s", title: "Renew loans", description: "Renew online.",
  status: "pending", version: 1, sequence: 1, session_number: 1, session_title: "Library", approved_at: null,
  clarification_required: false, acceptance_criteria: [], clarification_notes: [], sources: [],
};

function serve() {
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    if (path.includes("/catalog/")) return Response.json([]);
    const session = { session_id: "s", session_title: "Library", count: 1, status: "completed", summary: "", sources: [],
      created_at: new Date().toISOString(), source_count: 1 };
    if (path.includes("/requirements?")) return Response.json([row]);
    return Response.json(path.startsWith("/api/analyses?") ? [session] : session);
  }));
}

const names = () => ["Approve", "Reject", "Rewrite", "Reevaluate"]
  .filter((name) => screen.queryByRole("button", { name }));

async function opened(can?: Can) {
  serve();
  render(<Review approved={false} sid="s" setSid={() => {}} context={project} onContext={() => {}} can={can} />);
  await screen.findByRole("button", { name: "History" });
}

it("offers each decision only to a role that holds the permission the server checks", async () => {
  await opened(canOffer(ANALYST, true));
  // A Business Analyst was offered Approve and was refused only when pressing it.
  expect(names()).toEqual(["Rewrite", "Reevaluate"]);
  expect(screen.queryByRole("button", { name: "Delete REQ-001" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Delete analysis session" })).toBeNull();
  cleanup();

  await opened(canOffer(REVIEWER, true));
  expect(names()).toEqual(["Approve", "Reject", "Rewrite", "Reevaluate"]);
  expect(screen.getByRole("button", { name: "Delete REQ-001" })).toBeTruthy();
  expect(screen.getByRole("button", { name: "Delete analysis session" })).toBeTruthy();
});

it("offers everything where no workspace limits the screen, and the server decides", async () => {
  await opened();
  expect(names()).toEqual(["Approve", "Reject", "Rewrite", "Reevaluate"]);
});
