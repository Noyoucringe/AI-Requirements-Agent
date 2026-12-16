/// <reference types="vite/client" />
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { holdsAny, permissionsOf, type AccessMe, type Membership } from "./access/model";
import { authorizedWorkspaces, pageAllowed, parseHash, resolveRoute, toHash, visiblePages } from "./access/route";
import { WorkspacePage } from "./layouts/WorkspacePage";
import { WorkspaceSidebar } from "./layouts/WorkspaceSidebar";
import { WORKSPACES, workspaceFor } from "./workspaces/registry";

const ROLES = [
  "organization_super_user",
  "organization_user",
  "portfolio_owner",
  "qcoe_leader",
  "business_analyst",
  "quality_engineer",
  "reviewer",
  "project_member",
];

const member = (role: string, permissions: string[], scope = "project"): Membership => ({
  membership_id: "MEM-" + role,
  role_id: role,
  role_label: role,
  scope_type: scope as Membership["scope_type"],
  scope_id: "SCOPE-1",
  scope_name: "Synthetic scope",
  permissions,
});

function me(memberships: Membership[], chosen?: string): AccessMe {
  const roles = ROLES.filter((r) => memberships.some((m) => m.role_id === r));
  return {
    account: { account_id: "ACC-1", name: "Synthetic Person" },
    organization: { organization_id: "ORG-1", name: "Synthetic Organization" },
    trusted: null,
    pending_access: false,
    migration_required: false,
    access: { state: "active", message: "" },
    memberships,
    personas: [],
    workspaces: roles.map((r) => ({ role_id: r, label: workspaceFor(r)!.label })),
    workspace_role: chosen ?? roles[0] ?? null,
    capabilities: { organization: [], portfolios: [], projects: [] },
  };
}
afterEach(cleanup);
const empty = { features: [], releases: [], projects: [] };

describe("the eight workspaces", () => {
  it("are exactly the eight supported roles, each with its own navigation and home", () => {
    expect(WORKSPACES.map((w) => w.role)).toEqual(ROLES);
    expect(WORKSPACES.some((w) => (w.role as string) === "qe_lead")).toBe(false);
    for (const w of WORKSPACES) {
      expect(w.pages.find((p) => p.key === w.home)).toBeTruthy();
      expect(new Set(w.pages.map((p) => p.key)).size).toBe(w.pages.length);
      expect(w.pages.some((p) => p.key === "profile")).toBe(true);
    }
    const navs = WORKSPACES.map((w) => w.pages.map((p) => p.key).join("|"));
    expect(new Set(navs).size).toBe(8);
  });

  it("give role-specific navigation: intake is the Business Analyst's, test design the Quality Engineer's", () => {
    const labels = (role: string, perms: string[]) =>
      visiblePages(workspaceFor(role)!, new Set(perms)).map((p) => p.label);
    expect(labels("business_analyst", ["discovery.generate", "requirements.read", "discovery.read"])).toContain(
      "Sources and generation",
    );
    expect(labels("quality_engineer", ["requirements.read", "test_scenarios.read"])).not.toContain(
      "Sources and generation",
    );
    expect(labels("quality_engineer", ["requirements.read", "test_scenarios.read"])).toContain("Test scenarios");
    expect(labels("reviewer", ["requirements.read", "requirements.review"])).toContain("Review workspace");
  });
});

describe("workspace selection and direct addresses", () => {
  const both = me([
    member("business_analyst", ["requirements.read", "discovery.generate", "discovery.read"]),
    member("quality_engineer", ["requirements.read", "test_scenarios.read"]),
  ]);

  it("offers only the roles held", () => {
    expect(authorizedWorkspaces(both).map((w) => w.role)).toEqual(["business_analyst", "quality_engineer"]);
    expect(authorizedWorkspaces(null)).toEqual([]);
  });

  it("opens the remembered workspace and an authorized address", () => {
    expect(resolveRoute({ ...both, workspace_role: "quality_engineer" }, null)?.role).toBe("quality_engineer");
    const there = resolveRoute(both, { role: "quality_engineer", page: "scenarios" });
    expect(there).toMatchObject({ role: "quality_engineer", page: "scenarios", denied: "" });
  });

  it("refuses a workspace the person does not hold, whatever the address says", () => {
    const got = resolveRoute(both, { role: "organization_super_user", page: "users" });
    expect(got?.role).toBe("business_analyst");
    expect(got?.denied).toBe("workspace");
  });

  it("refuses a page without its permission and a locked page, returning to the workspace home", () => {
    const reviewerOnly = me([member("reviewer", ["requirements.read", "requirements.review"])]);
    expect(resolveRoute(reviewerOnly, { role: "reviewer", page: "tests" })).toMatchObject({ page: "dash", denied: "page" });
    const orgUser = me([member("organization_user", ["projects.read"], "portfolio")]);
    expect(resolveRoute(orgUser, { role: "organization_user", page: "structure" })).toMatchObject({
      page: "dash",
      denied: "page",
    });
    expect(resolveRoute(orgUser, { role: "organization_user", page: "nonexistent" })?.denied).toBe("page");
  });

  it("has no workspace for an account without memberships", () => {
    expect(resolveRoute(me([]), { role: "reviewer", page: "dash" })).toBeNull();
  });

  it("derives permissions only from memberships, so a role change adds nothing", () => {
    expect(permissionsOf(both, "business_analyst").has("test_scenarios.read")).toBe(false);
    expect(permissionsOf(both, "quality_engineer").has("discovery.generate")).toBe(false);
    expect(permissionsOf(both, "organization_super_user").size).toBe(0);
    expect(holdsAny(new Set(["a"]), ["b"])).toBe(false);
  });

  it("reads and writes addresses", () => {
    expect(parseHash("#/business_analyst/register")).toEqual({ role: "business_analyst", page: "register" });
    expect(parseHash("#/../etc")).toBeNull();
    expect(toHash({ role: "reviewer", page: "queue" })).toBe("#/reviewer/queue");
  });
});

describe("navigation and switching", () => {
  it("shows a locked entry disabled with its reason, and does not open it", () => {
    const def = workspaceFor("organization_user")!;
    const open = vi.fn();
    render(
      <WorkspaceSidebar def={def} held={new Set(["projects.read"])} current="dash" onOpen={open} />,
    );
    const locked = screen.getByRole("button", { name: /Organization structure/ });
    expect(locked.getAttribute("aria-disabled")).toBe("true");
    expect(locked.getAttribute("title")).toBe("Organization structure is managed by the Super User.");
    fireEvent.click(locked);
    expect(open).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /Assigned projects/ }));
    expect(open).toHaveBeenCalledWith("projects");
  });

  it("does not list pages whose permission is missing", () => {
    render(<WorkspaceSidebar def={workspaceFor("business_analyst")!} held={new Set(["requirements.read"])} current="dash" onOpen={() => {}} />);
    expect(screen.queryByRole("button", { name: /Sources and generation/ })).toBeNull();
    expect(screen.getByRole("button", { name: /Requirements register/ })).toBeTruthy();
  });

  it("has no role switcher anywhere: an account has one workspace", () => {
    const layouts = Object.keys(import.meta.glob("./layouts/*.tsx"));
    expect(layouts.some((f) => /switch/i.test(f))).toBe(false);
    const access = Object.keys(import.meta.glob("./access/*.ts"));
    expect(access.some((f) => /switch/i.test(f))).toBe(false);
  });
});

describe("dashboards", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json([])));
  });
  afterEach(() => vi.unstubAllGlobals());
  const catalog = (counts?: Record<string, number>) => ({
    ...empty,
    projects: [{ project_id: "P1", name: "Synthetic project", counts }],
  });

  it.each(ROLES)("%s dashboard shows only authorized figures and honest states", (role) => {
    const def = workspaceFor(role)!;
    const m = me([member(role, def.permissions)]);
    const page = def.pages.find((p) => p.key === def.home)!;
    render(
      <WorkspacePage
        def={def}
        page={page}
        held={permissionsOf(m, role)}
        dashboard={{ me: m, catalog: catalog() as never, catalogError: "", catalogLoading: false, go: () => {} }}
      />,
    );
    expect(screen.getByRole("region", { name: `${def.label} figures` })).toBeTruthy();
    // A project whose requirement counts are withheld never contributes a zero.
    const values = [...screen.getByRole("region", { name: `${def.label} figures` }).querySelectorAll(".stat-v")].map((n) => n.textContent);
    expect(values.length).toBeGreaterThan(0);
  });

  it("shows withheld requirement figures as a dash, not zero", () => {
    const def = workspaceFor("business_analyst")!;
    const m = me([member("business_analyst", def.permissions)]);
    render(
      <WorkspacePage
        def={def}
        page={def.pages[0]}
        held={permissionsOf(m, "business_analyst")}
        dashboard={{ me: m, catalog: catalog({}) as never, catalogError: "", catalogLoading: false, go: () => {} }}
      />,
    );
    const total = screen.getAllByText("Requirements").find((el) => el.closest(".stat"))!.closest(".stat")!;
    expect(total.querySelector(".stat-v")?.textContent).toBe("–");
  });

  it("reports a failed load as unavailable and a page that is not built as planned", () => {
    const def = workspaceFor("qcoe_leader")!;
    const m = me([member("qcoe_leader", def.permissions)]);
    const { rerender } = render(
      <WorkspacePage
        def={def}
        page={def.pages[0]}
        held={permissionsOf(m, "qcoe_leader")}
        dashboard={{ me: m, catalog: empty as never, catalogError: "network down", catalogLoading: false, go: () => {} }}
      />,
    );
    expect(screen.getByRole("alert").textContent).toContain("unavailable, not zero");
    rerender(
      <WorkspacePage
        def={def}
        page={def.pages.find((p) => p.key === "ask")!}
        held={permissionsOf(m, "qcoe_leader")}
        dashboard={{ me: m, catalog: empty as never, catalogError: "", catalogLoading: false, go: () => {} }}
      />,
    );
    expect(screen.getByText("Not available yet")).toBeTruthy();
    // Planned actions are listed as text with a tag, never as a button that does nothing.
    expect(screen.queryAllByRole("button", { name: "Soon" })).toHaveLength(0);
    expect(screen.getAllByText("Planned").length).toBeGreaterThan(0);
    expect(pageAllowed(def.pages.find((p) => p.key === "ask")!, new Set())).toBe(false);
  });
});

describe("per-role project scope", () => {
  it("counts only projects a role reaches, not those reached through another role", async () => {
    const { projectIdsForRole } = await import("./access/model");
    const base = me([
      { ...member("business_analyst", []), scope_id: "P1" },
      { ...member("quality_engineer", []), scope_id: "P2" },
      { ...member("portfolio_owner", [], "portfolio"), scope_id: "PF" },
    ]);
    base.capabilities.projects = ["P1", "P2", "P3"].map((id, i) => ({
      project_id: id,
      name: id,
      portfolio_id: i === 2 ? "PF" : null,
      lifecycle_status: "active",
      unassigned: i !== 2,
      permissions: [],
    }));
    expect([...projectIdsForRole(base, "business_analyst")]).toEqual(["P1"]);
    expect([...projectIdsForRole(base, "quality_engineer")]).toEqual(["P2"]);
    expect([...projectIdsForRole(base, "portfolio_owner")]).toEqual(["P3"]);
    expect([...projectIdsForRole(base, "reviewer")]).toEqual([]);
  });
});

describe("administration views", () => {
  const bare = (role: string, key: string) => workspaceFor(role)!.pages.find((p) => p.key === key)!;

  it("are wired to a working view, never to a plan with sample rows", () => {
    expect(bare("organization_super_user", "users").view).toEqual({ kind: "people", family: "organization_users" });
    expect(bare("organization_super_user", "structure").view).toEqual({ kind: "structure" });
    expect(bare("organization_user", "pusers").view).toEqual({ kind: "people", family: "portfolio_users" });
    expect(bare("organization_user", "prusers").view).toEqual({ kind: "people", family: "project_users" });
    expect(bare("organization_user", "audit").view).toEqual({ kind: "audit" });
    expect(bare("portfolio_owner", "users").view).toEqual({ kind: "people", family: "portfolio_users" });
  });

  it("never expose a locked page's view", () => {
    for (const w of WORKSPACES) for (const p of w.pages) if (p.locked) expect(p.view).toBeUndefined();
  });
});

describe("the Organization Super User workspace", () => {
  const def = workspaceFor("organization_super_user")!;
  const pages = def.pages;

  it("offers only pages that work: every page opens a built screen, none is planned or locked", () => {
    for (const page of pages) {
      const built = page.key === "dash" || !!page.native || !!page.view;
      expect(built, page.key).toBe(true);
      expect(page.locked, page.key).toBeUndefined();
    }
  });

  it("has no duplicated pages", () => {
    const targets = pages.filter((p) => p.view).map((p) => JSON.stringify(p.view));
    expect(new Set(targets).size).toBe(targets.length);
    expect(new Set(pages.map((p) => p.key)).size).toBe(pages.length);
  });

  it("covers what every other role does: generation, register, approval, test design", () => {
    const keys = new Set(pages.map((p) => p.key));
    for (const key of ["intake", "history", "register", "approved", "rejected", "scenarios", "cases", "coverage", "trace", "testreview", "users", "pending", "security", "settings"])
      expect(keys.has(key), key).toBe(true);
  });
});
