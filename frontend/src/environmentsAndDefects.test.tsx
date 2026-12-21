import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { setCsrf } from "./api";
import { DefectReview } from "./functional/DefectReview";

afterEach(() => {
  cleanup();
  setCsrf(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const reply = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

describe("defect review", () => {
  it("lets a person decide and publishes only an approved defect", async () => {
    let state = "pending_review";
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST" && url.endsWith("/review")) {
        state = JSON.parse(String(init.body)).decision;
        return reply({ state });
      }
      return reply({ defects: [{ id: "BUG-1", severity: "high", feature: "Name", expected: "e", actual: "a",
        review: { state, version: state === "pending_review" ? 0 : 1, issue: null } }] });
    }));
    render(<DefectReview sessionId="FTS-1" canPublish />);
    expect(await screen.findByText("BUG-1")).toBeTruthy();
    expect(screen.queryByText("Publish to Jira")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(await screen.findByText("Publish to Jira")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  });
});
