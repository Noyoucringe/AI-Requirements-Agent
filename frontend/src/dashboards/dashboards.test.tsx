import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { permissionsOf, type AccessMe, type Membership } from "../access/model";
import { ACCOUNT_KEY, forgetPreviousAccount } from "../access/session";
import { WorkspacePage } from "../layouts/WorkspacePage";
import { workspaceFor } from "../workspaces/registry";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  localStorage.clear();
});

const ROLES = ["organization_super_user", "organization_user", "portfolio_owner", "qcoe_leader", "business_analyst", "quality_engineer", "reviewer", "project_member"];
const member = (role: string, permissions: string[], scope = "project", id = "P1"): Membership => ({
  membership_id: "MEM-" + role, role_id: role, role_label: role, scope_type: scope as Membership["scope_type"],
  scope_id: id, scope_name: "Synthetic scope", permissions,
});
const me = (memberships: Membership[], projects: AccessMe["capabilities"]["projects"] = []): AccessMe => ({
  account: { account_id: "ACC-1", name: "Synthetic Person" },
  organization: { organization_id: "ORG-1", name: "Synthetic Organization" },
  trusted: null, pending_access: false, migration_required: false, memberships, personas: [],
  workspaces: ROLES.filter((r) => memberships.some((m) => m.role_id === r)).map((r) => ({ role_id: r, label: workspaceFor(r)!.label })),
  workspace_role: null,
  capabilities: { organization: [], portfolios: [], projects },
});
const project = (id: string, portfolio: string | null = null) => ({
  project_id: id, name: "Project " + id, portfolio_id: portfolio, lifecycle_status: "active", unassigned: !portfolio, permissions: [],
});
const counts = { total: 43, pending: 40, approved: 1, rejected: 2, analyses: 6 };

function show(role: string, memberships: Membership[], opts: { projects?: AccessMe["capabilities"]["projects"]; withCounts?: boolean; go?: (k: string) => void } = {}) {
  const def = workspaceFor(role)!;
  const m = me(memberships, opts.projects ?? [project("P1")]);
  const ids = new Set((opts.projects ?? [project("P1")]).map((p) => p.project_id));
  render(
    <WorkspacePage
      def={def}
      page={def.pages.find((p) => p.key === def.home)!}
      held={permissionsOf(m, role)}
      dashboard={{
        me: m,
        catalog: { features: [], releases: [], projects: [...ids].map((id) => ({ project_id: id, name: "Project " + id, counts: opts.withCounts === false ? undefined : counts })) } as never,
        catalogError: "", catalogLoading: false, go: opts.go ?? (() => {}),
      }}
    />,
  );
}

function api(routes: Record<string, unknown>) {
  const calls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    calls.push(url);
    const hit = Object.keys(routes).find((k) => url.includes(k));
    if (!hit) return Response.json({ detail: "Not found." }, { status: 404 });
    const v = routes[hit];
    return v instanceof Response ? v : Response.json(v);
  }));
  return calls;
}

beforeEach(() => api({}));

describe("Organization Control Center", () => {
  const superPerms = ["organization_users.read", "organization_users.create", "projects.read", "portfolios.read", "audit.read", "organization.read", "integrations.read"];

  it("replaces the old Control Center: no single-administrator text, no Soon labels, no content actions", async () => {
    api({ "/access/users": [{ kind: "membership", account_id: "A1", role_label: "Organization Super User", status: "active" }, { kind: "invitation", account_id: null, role_label: "Business Analyst", status: "pending" }] });
    show("organization_super_user", [member("organization_super_user", superPerms, "organization", "ORG-1")]);
    expect(screen.getByRole("heading", { name: "Organization Control Center" })).toBeTruthy();
    expect(await screen.findByText("1 invited · 0 revoked")).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/No other users exist|one administrator account/);
    expect(screen.queryByText("Soon")).toBeNull();
    expect(screen.queryByRole("button", { name: /Generate Requirements/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Review Requirements/i })).toBeNull();
  });

  it("counts a person once per role even when several scopes grant it", async () => {
    const row = (account: string, role: string) => ({ kind: "membership", account_id: account, role_label: role, status: "active" });
    api({ "/access/users": [row("A1", "Organization User"), row("A1", "Organization User"), row("A2", "Organization User")] });
    show("organization_super_user", [member("organization_super_user", superPerms, "organization", "ORG-1")]);
    const list = await screen.findByRole("list", { name: "People by role" });
    expect(within(list).getByText("Organization User").closest("li")!.textContent).toContain("2");
    expect(screen.getByText("Organization users").closest(".stat")!.querySelector(".stat-v")?.textContent).toBe("2");
  });

  it("never shows requirement figures built from another role's content access", () => {
    // The same person also holds Business Analyst on P1, so the catalog carries counts for it.
    show("organization_super_user", [member("organization_super_user", superPerms, "organization", "ORG-1"), member("business_analyst", ["requirements.read"])]);
    expect(screen.queryByText("Requirements")).toBeNull();
    expect(screen.queryByText("43")).toBeNull();
    expect(screen.queryByText("40")).toBeNull();
  });

  it("counts projects without a portfolio from the server's list, and lists them", () => {
    show("organization_super_user", [member("organization_super_user", superPerms, "organization", "ORG-1")], { projects: [project("P1"), project("P2", "PF-1")] });
    const stat = screen.getByText("Projects without a portfolio").closest(".stat")!;
    expect(stat.querySelector(".stat-v")?.textContent).toBe("1");
    expect(screen.getByText("No portfolio")).toBeTruthy();
  });

  it("opens the existing administration pages from its tiles", () => {
    const go = vi.fn();
    show("organization_super_user", [member("organization_super_user", superPerms.concat(["organization.manage_structure"]), "organization", "ORG-1")], { go });
    fireEvent.click(screen.getByRole("button", { name: /Users and roles/ }));
    fireEvent.click(screen.getByRole("button", { name: /Security and audit/ }));
    fireEvent.click(screen.getByRole("button", { name: /Organization structure/ }));
    expect(go.mock.calls.map((c) => c[0])).toEqual(["users", "security", "structure"]);
    // Nothing planned is offered: every tile opens a working page, and none is a dead end.
    expect(screen.queryByText("Enterprise integrations")).toBeNull();
    expect(document.querySelector(".tile .soon-tag")).toBeNull();
  });

  it("says plainly when the people list is unavailable", async () => {
    api({ "/access/users": Response.json({ detail: "Not allowed." }, { status: 403 }) });
    show("organization_super_user", [member("organization_super_user", superPerms, "organization", "ORG-1")]);
    expect(await screen.findByText(/People could not be loaded/)).toBeTruthy();
    const stat = screen.getByText("Organization users").closest(".stat")!;
    expect(stat.querySelector(".stat-v")?.textContent).toBe("–");
  });
});

describe("each workspace has its own dashboard", () => {
  it("uses a different set of panels and work areas for every role", async () => {
    const seen = new Map<string, string>();
    for (const role of ROLES) {
      const def = workspaceFor(role)!;
      show(role, [member(role, [...def.permissions, "requirements.read", "projects.read", "portfolios.read", "test_scenarios.read", "test_cases.read", "coverage.read"], role.startsWith("organization") ? "organization" : "project", role.startsWith("organization") ? "ORG-1" : "P1")]);
      await waitFor(() => expect(document.querySelector(".stat-grid")).toBeTruthy());
      const signature = [...document.querySelectorAll("h2.ch")].map((n) => n.textContent).join("|") + "#" + [...document.querySelectorAll(".tile b")].map((n) => n.textContent).join("|");
      seen.set(role, signature);
      cleanup();
    }
    // The two organization roles share the Organization Control Center layout by design.
    expect(new Set(seen.values()).size).toBeGreaterThanOrEqual(7);
    expect(seen.get("quality_engineer")).toContain("Your queue");
    expect(seen.get("reviewer")).toContain("Review queue");
    expect(seen.get("business_analyst")).toContain("Needs your attention");
    expect(seen.get("portfolio_owner")).toContain("Projects requiring attention");
    expect(seen.get("project_member")).toContain("Your access");
  });
});

describe("figures come from the data the role may read", () => {
  const qe = ["requirements.read", "test_scenarios.read", "test_cases.read", "coverage.read", "traceability.read"];
  it("sums test design and coverage from the server for a Quality Engineer", async () => {
    api({
      "/test-design/scenarios": [{ status: "draft" }, { status: "approved" }],
      "/test-design/cases": [{ status: "draft" }, { status: "rejected" }, { status: "in_review" }],
      "/test-design/coverage": { requirements: 1, criteria: 4, covered_by_case: 0.5, covered_by_approved_case: 0.25 },
    });
    show("quality_engineer", [member("quality_engineer", qe)]);
    expect(await screen.findByText("1 draft · 1 approved")).toBeTruthy();
    expect(screen.getByText("50%")).toBeTruthy();
    expect(screen.getByText("2 criteria without a test case")).toBeTruthy();
    expect(screen.getByText("1 item returned or rejected")).toBeTruthy();
  });

  it("reports unavailable instead of zero when a figure fails to load", async () => {
    api({ "/test-design/": Response.json({ detail: "Failed." }, { status: 500 }) });
    show("quality_engineer", [member("quality_engineer", qe)]);
    await waitFor(() => expect(screen.getAllByText("Unavailable").length).toBeGreaterThan(0));
    const stat = screen.getByText("Scenarios").closest(".stat")!;
    expect(stat.querySelector(".stat-v")?.textContent).toBe("–");
  });

  it("does not request test design a role may not read", async () => {
    const calls = api({});
    show("business_analyst", [member("business_analyst", ["requirements.read", "discovery.generate"])]);
    await screen.findByRole("heading", { name: "My workbench" });
    expect(calls.some((u) => u.includes("/test-design/"))).toBe(false);
  });

  it("lays out five Business Analyst figures without a stranded row and shows real counts", () => {
    show("business_analyst", [member("business_analyst", ["requirements.read", "discovery.generate"])]);
    const stats = document.querySelectorAll(".stat-grid > .stat");
    expect(stats).toHaveLength(5);
    expect(within(screen.getByRole("region", { name: "Business Analyst figures" })).getByText("43")).toBeTruthy();
    expect(screen.getByText("40 requirements awaiting review")).toBeTruthy();
    expect(screen.getByText("2 requirements rejected, to revise")).toBeTruthy();
  });

  it("shows a dash for requirement figures when the role lacks requirement access", () => {
    show("business_analyst", [member("business_analyst", ["discovery.generate"])]);
    const stat = screen.getAllByText("Requirements").map((e) => e.closest(".stat")!).find(Boolean)!;
    expect(stat.querySelector(".stat-v")?.textContent).toBe("–");
  });
});

describe("a different account never inherits the previous account's address or project", () => {
  it("clears the address and project but not the theme", () => {
    window.history.replaceState(null, "", "/#/organization_super_user/dash");
    localStorage.setItem("studio-project", "PROJECT-OLD");
    localStorage.setItem(ACCOUNT_KEY, "ACC-OLD");
    localStorage.setItem("studio-theme", "dark");
    forgetPreviousAccount();
    expect(window.location.hash).toBe("");
    expect(localStorage.getItem("studio-project")).toBeNull();
    expect(localStorage.getItem("studio-theme")).toBe("dark");
  });
});
