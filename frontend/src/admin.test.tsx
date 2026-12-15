import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { setCsrf } from "./api";
import { AccessPeople } from "./admin/AccessPeople";
import { AuditTrail } from "./admin/AuditTrail";
import { OrganizationStructure } from "./admin/OrganizationStructure";
import type { AccessMe } from "./access/model";

afterEach(() => {
  cleanup();
  setCsrf(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const me = {
  organization: { organization_id: "ORG-1", name: "Synthetic Organization" },
  capabilities: { organization: [], portfolios: [{ portfolio_id: "PF-1", name: "Portfolio A" }], projects: [] },
} as unknown as AccessMe;

const person = (over = {}) => ({
  membership_id: "MEM-1",
  account_id: "ACC-1",
  name: "Sam Synthetic",
  email: "sam@example.test",
  role_id: "business_analyst",
  role_label: "Business Analyst",
  scope_type: "project",
  scope_id: "P1",
  scope_name: "Project A1",
  status: "active",
  permissions: ["requirements.read", "discovery.read"],
  can: { revoke: true, restore: false, remove_access: false },
  ...over,
});

function serve(routes: Record<string, () => Response>) {
  const calls: { url: string; method: string }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, method: init?.method ?? "GET" });
      const hit = Object.keys(routes).find((k) => url.includes(k));
      return hit ? routes[hit]() : Response.json({ detail: "Not found." }, { status: 404 });
    }),
  );
  return calls;
}

describe("people and access", () => {
  it("lists people and offers only the actions the server allowed", async () => {
    serve({ "/api/access/users": () => Response.json([person(), person({ membership_id: "MEM-2", name: "Pat", email: "pat@example.test", can: { revoke: false, restore: false, remove_access: false } })]) });
    render(<AccessPeople family="project_users" me={me} />);
    expect(await screen.findByText("Sam Synthetic")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Revoke" })).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Restore" })).toBeNull();
  });

  it("revokes only after confirmation and then reloads", async () => {
    const calls = serve({
      "/revoke": () => Response.json({}),
      "/api/access/users": () => Response.json([person()]),
    });
    render(<AccessPeople family="project_users" me={me} />);
    fireEvent.click(await screen.findByRole("button", { name: "Revoke" }));
    expect(calls.some((c) => c.url.includes("/revoke"))).toBe(false);
    fireEvent.click(screen.getAllByRole("button", { name: "Revoke" }).at(-1)!);
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/memberships/MEM-1/revoke") && c.method === "POST")).toBe(true));
    expect(await screen.findByText(/Revoke done for Sam Synthetic/)).toBeTruthy();
  });

  it("shows a refusal from the server instead of an empty list", async () => {
    serve({ "/api/access/users": () => Response.json({ detail: "You do not have permission to view these users." }, { status: 403 }) });
    render(<AccessPeople family="organization_users" me={me} />);
    expect((await screen.findByRole("alert")).textContent).toContain("permission");
    expect(screen.queryByText("Nobody to show")).toBeNull();
  });

  it("says plainly when nobody is listed", async () => {
    serve({ "/api/access/users": () => Response.json([]) });
    render(<AccessPeople family="portfolio_users" me={me} />);
    expect(await screen.findByText("Nobody to show")).toBeTruthy();
  });
});

describe("audit and structure", () => {
  it("shows audit events read-only, with no edit controls", async () => {
    serve({ "/api/access/audit": () => Response.json([{ audit_id: "A1", at: "2026-12-15T10:00:00Z", action: "membership.grant", actor_account_id: "ACC-9", outcome: "success", resource_type: "membership", resource_id: "MEM-1" }]) });
    render(<AuditTrail />);
    expect(await screen.findByText("membership.grant")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /delete|edit/i })).toBeNull();
  });

  it("offers creation only where the server says it is allowed", async () => {
    const body = {
      organization: { organization_id: "ORG-1", name: "Synthetic Organization", status: "active" },
      clients: [], business_units: [],
      portfolios: [{ portfolio_id: "PF-1", name: "Portfolio A", status: "active", project_count: 2 }],
      can: { manage_structure: false, create_portfolio: false },
    };
    serve({ "/api/organization/structure": () => Response.json(body) });
    render(<OrganizationStructure />);
    expect(await screen.findByText("Portfolio A")).toBeTruthy();
    expect(screen.queryByLabelText("New customer name")).toBeNull();
    expect(screen.queryByLabelText("New portfolio name")).toBeNull();
  });
});
