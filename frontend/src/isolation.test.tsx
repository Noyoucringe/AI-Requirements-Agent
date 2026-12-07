import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { emptyContext } from "./Projects";
import { Review } from "./Review";
import { History } from "./History";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const projects = [
  { project_id: "pa", name: "Project A", description: "" },
  { project_id: "pb", name: "Project B", description: "" },
];

function requirement(project: string, title: string) {
  return {
    requirement_id: project === "pa" ? "REQ-000001" : "REQ-000002",
    project_id: project,
    feature_id: "f-" + project,
    release_id: "r-" + project,
    session_id: "s-" + project,
    title,
    category: "Functional",
    description: title + " description",
    acceptance_criteria: [],
    clarification_notes: [],
    sources: [],
    status: "pending",
    version: 1,
    sequence: 1,
  };
}

it("never shows a previous project's late response after switching projects", async () => {
  const calls: string[] = [];
  let releaseA: () => void = () => {};
  const slowA = new Promise<void>((resolve) => (releaseA = resolve));
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      calls.push(url);
      if (url.startsWith("/api/catalog/projects")) return Response.json(projects);
      if (url.includes("/catalog/")) return Response.json([]);
      if (url.startsWith("/api/analyses?")) return Response.json([]);
      if (url.includes("project_id=pa")) {
        await slowA;
        return Response.json([requirement("pa", "Alpha requirement")]);
      }
      return Response.json([requirement("pb", "Beta requirement")]);
    }),
  );
  const props = { approved: true, sid: "", setSid: () => {}, onContext: () => {} };
  const { rerender } = render(<Review {...props} context={{ ...emptyContext, project_id: "pa" }} />);
  rerender(<Review {...props} context={{ ...emptyContext, project_id: "pb" }} />);
  expect(await screen.findByText("Beta requirement")).toBeTruthy();
  releaseA();
  await new Promise((r) => setTimeout(r, 50));
  expect(screen.queryByText("Alpha requirement")).toBeNull();
  // Every requirement request named a project.
  expect(calls.filter((c) => c.includes("/requirements")).every((c) => /project_id=p[ab]/.test(c))).toBe(true);
});

it("asks for a project instead of listing all projects", async () => {
  const fetch = vi.fn(async (url: string) =>
    Response.json(url.startsWith("/api/catalog/projects") ? projects : []),
  );
  vi.stubGlobal("fetch", fetch);
  render(<Review approved={false} sid="" setSid={() => {}} context={emptyContext} onContext={() => {}} />);
  expect(await screen.findByText(/Requirements are reviewed one project at a time/)).toBeTruthy();
  const picker = screen.getByLabelText("Select Project") as HTMLSelectElement;
  expect([...picker.options].map((o) => o.text)).not.toContain("All projects");
  await waitFor(() => expect(picker.options.length).toBe(3));
  expect(fetch.mock.calls.some(([u]) => String(u).includes("/requirements") || String(u).startsWith("/api/analyses"))).toBe(false);
  cleanup();
  render(<History context={emptyContext} onContext={() => {}} onReview={() => {}} />);
  expect(await screen.findByText(/Analysis history is shown one project at a time/)).toBeTruthy();
  expect(fetch.mock.calls.some(([u]) => String(u).startsWith("/api/analyses"))).toBe(false);
});
