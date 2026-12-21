import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { setCsrf } from "./api";
import { DefectReview } from "./functional/DefectReview";
import { TestingEnvironments } from "./functional/TestingEnvironments";

afterEach(() => {
  cleanup();
  setCsrf(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const reply = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

describe("testing environments", () => {
  it("names a credential but never asks for one, and starts testing only when authorized and current", async () => {
    const calls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push((init?.method ?? "GET") + " " + url);
      return reply({ types: ["staging"], environments: [
        { environment_id: "TE-1", project_id: "P", name: "Golf staging", type: "staging", base_url: "https://s.example",
          scope: null, allowed_writes: [], auth: { method: "form", credential_ref: "GOLF" }, read_only: true,
          authorization: { state: "authorized", current: true } },
        { environment_id: "TE-2", project_id: "P", name: "Changed", type: "staging", base_url: "https://c.example",
          scope: null, allowed_writes: [], auth: { method: "none" }, read_only: true,
          authorization: { state: "authorized", current: false } },
      ] });
    }));
    const started = vi.fn();
    render(<TestingEnvironments projects={[{ project_id: "P", name: "Golf" }]} canManage onStarted={started} />);
    expect(await screen.findByText("Golf staging")).toBeTruthy();
    expect(screen.queryByLabelText(/password/i)).toBeNull();
    expect(screen.getAllByRole("button", { name: "Start testing" })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Start testing" }));
    await waitFor(() => expect(started).toHaveBeenCalled());
    expect(calls.some((c) => c.startsWith("POST") && c.includes("/functional-tests/sessions"))).toBe(true);
  });

  it("offers no management to someone who may only read", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply({ types: [], environments: [] })));
    render(<TestingEnvironments projects={[{ project_id: "P", name: "Golf" }]} canManage={false} onStarted={() => {}} />);
    expect(await screen.findByText(/No testing environment/)).toBeTruthy();
    expect(screen.queryByText("Add an environment")).toBeNull();
  });
});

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
