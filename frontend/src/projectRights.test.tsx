import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import {
  canOffer,
  permissionsOf,
  projectHomes,
  type AccessMe,
  type Can,
  type Membership,
  type PortfolioCapability,
  type ProjectHomes,
} from "./access/model";
import { ContextPicker, emptyContext, Projects } from "./Projects";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

// Permission sets as the server's role table grants them (backend/app/rbac/permissions.py).
const MEMBER = ["projects.read", "requirements.read", "actions.read"];
// An Organization User or a Portfolio Owner inside a portfolio: they create and edit projects
// there and never delete them.
const PORTFOLIO_ADMIN = [
  "portfolios.read", "portfolios.update", "projects.read", "projects.create", "projects.update",
  "projects.activate", "projects.assign_users", "actions.read",
];
// The Super User holds every permission across the organization.
const SUPER_USER = [...PORTFOLIO_ADMIN, "requirements.read", "projects.delete"];

const portfolio = (id: string, name: string, permissions: string[]): PortfolioCapability => ({
  portfolio_id: id,
  name,
  status: "active",
  permissions,
});

/** The server's answer for one person (GET /api/access/me), reduced to what these screens read. */
function person(
  role: string,
  memberships: Pick<Membership, "scope_type" | "scope_id" | "permissions">[],
  capabilities: { organization?: string[]; portfolios?: PortfolioCapability[] } = {},
): AccessMe {
  return {
    account: { account_id: "ACC-1", name: "Synthetic Person" },
    organization: { organization_id: "ORG-1", name: "Synthetic Organization" },
    trusted: null,
    pending_access: false,
    migration_required: false,
    memberships: memberships.map((m, i) => ({ membership_id: "MEM-" + i, role_id: role, role_label: role, ...m })),
    personas: [],
    workspaces: [{ role_id: role, label: role }],
    workspace_role: role,
    capabilities: {
      organization: capabilities.organization ?? [],
      portfolios: capabilities.portfolios ?? [],
      projects: [],
    },
  };
}

type Who = { can: Can; homes: ProjectHomes };
/** What main.tsx hands a page: `can` from the role's permissions, `homes` from the same answer. */
const asApp = (me: AccessMe, role: string): Who => ({
  can: canOffer(permissionsOf(me, role), true),
  homes: projectHomes(me),
});

// Creates projects only inside the portfolios Health and Retail. The server also lists Banking,
// where projects.create is not among their permissions: it must not be offered.
const organizationUser = asApp(
  person(
    "organization_user",
    [
      { scope_type: "portfolio", scope_id: "PF-HEALTH", permissions: PORTFOLIO_ADMIN },
      { scope_type: "portfolio", scope_id: "PF-RETAIL", permissions: PORTFOLIO_ADMIN },
    ],
    {
      organization: ["organization.read"],
      portfolios: [
        portfolio("PF-BANK", "Banking", ["portfolios.read", "projects.read"]),
        portfolio("PF-HEALTH", "Health", PORTFOLIO_ADMIN),
        portfolio("PF-RETAIL", "Retail", PORTFOLIO_ADMIN),
      ],
    },
  ),
  "organization_user",
);
const portfolioOwner = asApp(
  person(
    "portfolio_owner",
    [{ scope_type: "portfolio", scope_id: "PF-HEALTH", permissions: PORTFOLIO_ADMIN }],
    { portfolios: [portfolio("PF-HEALTH", "Health", PORTFOLIO_ADMIN)] },
  ),
  "portfolio_owner",
);
const superUserAnswer = (portfolios: PortfolioCapability[]) =>
  person(
    "organization_super_user",
    [{ scope_type: "organization", scope_id: "ORG-1", permissions: SUPER_USER }],
    { organization: SUPER_USER, portfolios },
  );
const superUser = asApp(
  superUserAnswer([portfolio("PF-BANK", "Banking", SUPER_USER), portfolio("PF-HEALTH", "Health", SUPER_USER)]),
  "organization_super_user",
);
const projectMember = asApp(
  person("project_member", [{ scope_type: "project", scope_id: "p", permissions: MEMBER }]),
  "project_member",
);

const rows = {
  projects: [{ project_id: "p", name: "Hospital", description: "", counts: { features: 1, releases: 1 } }],
  features: [{ project_id: "p", feature_id: "f", name: "Patients", description: "" }],
  releases: [{ project_id: "p", release_id: "r", name: "v1", description: "" }],
};
type Sent = { url: string; method: string; body: Record<string, unknown> };
/** A catalog that answers reads and records every write the page sends. */
function serve() {
  const sent: Sent[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      if (method !== "GET") {
        sent.push({ url, method, body: JSON.parse(String(init?.body ?? "{}")) });
        return Response.json({ project_id: "new", name: "Clinic", description: "" });
      }
      return Response.json(rows[url.split("/").pop() as keyof typeof rows] ?? []);
    }),
  );
  return sent;
}

/** Without `who` the page is as in local mode: no workspace limits it and the server decides. */
const page = (who?: Who) => (
  <Projects selected="p" onSelect={() => {}} onGenerate={() => {}} onReview={() => {}} {...who} />
);
const optionsOf = (select: HTMLElement) => within(select).getAllByRole("option").map((o) => o.textContent);
const portfolioField = () => screen.getByLabelText("Portfolio") as HTMLSelectElement;
const save = () => screen.getByRole("button", { name: "Save" }) as HTMLButtonElement;
function nameIt(text: string) {
  fireEvent.change(screen.getByLabelText("Name"), { target: { value: text } });
}
async function openNewProject() {
  fireEvent.click(await screen.findByRole("button", { name: "Create New Project" }));
  await screen.findByRole("dialog", { name: "New project" });
}

// --- New project: the portfolio chooser ----------------------------------------------------

it("reads where a project may be created from the server's own answer", () => {
  // Only portfolios whose permissions include projects.create, and no unassigned project.
  expect(organizationUser.homes).toEqual({
    portfolios: [
      { portfolio_id: "PF-HEALTH", name: "Health" },
      { portfolio_id: "PF-RETAIL", name: "Retail" },
    ],
    unassigned: false,
  });
  expect(portfolioOwner.homes).toEqual({ portfolios: [{ portfolio_id: "PF-HEALTH", name: "Health" }], unassigned: false });
  // projects.create across the organization also allows an unassigned project.
  expect(superUser.homes.unassigned).toBe(true);
  expect(superUser.homes.portfolios.map((p) => p.name)).toEqual(["Banking", "Health"]);
  expect(projectMember.homes).toEqual({ portfolios: [], unassigned: false });
  // Without an answer (local mode) nothing limits the form: it is as it always was.
  expect(projectHomes(null)).toEqual({ portfolios: [], unassigned: true });
});

it("offers New project a chooser of the portfolios where projects.create is held, and sends the choice", async () => {
  const sent = serve();
  render(page(organizationUser));
  await openNewProject();
  const chooser = portfolioField();
  // Banking is listed by the server but projects.create is not held there, so it is not offered.
  expect(optionsOf(chooser)).toEqual(["Select a portfolio", "Health", "Retail"]);
  expect(chooser.value).toBe("");
  nameIt("Clinic");
  // Someone who may create only inside a portfolio cannot save without choosing one.
  expect(save().disabled).toBe(true);
  fireEvent.change(chooser, { target: { value: "PF-RETAIL" } });
  expect(save().disabled).toBe(false);
  fireEvent.click(save());
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toEqual({
    url: "/api/catalog/projects",
    method: "POST",
    body: { name: "Clinic", description: "", project_id: null, portfolio_id: "PF-RETAIL" },
  });
});

it("starts New project on the only portfolio a person may create into", async () => {
  const sent = serve();
  render(page(portfolioOwner));
  await openNewProject();
  expect(optionsOf(portfolioField())).toEqual(["Select a portfolio", "Health"]);
  expect(portfolioField().value).toBe("PF-HEALTH");
  nameIt("Clinic");
  expect(save().disabled).toBe(false);
  fireEvent.click(save());
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0].body.portfolio_id).toBe("PF-HEALTH");
});

it("sends the portfolio from the picker's New project too", async () => {
  const sent = serve();
  render(<ContextPicker value={emptyContext} onChange={() => {}} create {...organizationUser} />);
  fireEvent.click(screen.getByRole("button", { name: "New project" }));
  expect(optionsOf(portfolioField())).toEqual(["Select a portfolio", "Health", "Retail"]);
  nameIt("Clinic");
  fireEvent.change(portfolioField(), { target: { value: "PF-HEALTH" } });
  fireEvent.click(save());
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0]).toMatchObject({ url: "/api/catalog/projects", method: "POST", body: { portfolio_id: "PF-HEALTH" } });
});

it("keeps the unassigned path, and the request it sent, for someone who holds projects.create across the organization", async () => {
  const sent = serve();
  render(page(superUser));
  await openNewProject();
  expect(optionsOf(portfolioField())).toEqual(["No portfolio (unassigned)", "Banking", "Health"]);
  expect(portfolioField().value).toBe("");
  nameIt("Clinic");
  fireEvent.click(save());
  await waitFor(() => expect(sent).toHaveLength(1));
  // Left on its default the request is exactly the one sent before the chooser existed.
  expect(sent[0].body).toEqual({ name: "Clinic", description: "", project_id: null });
});

it("lets someone who holds projects.create across the organization create inside a portfolio", async () => {
  const sent = serve();
  render(page(superUser));
  await openNewProject();
  nameIt("Clinic");
  fireEvent.change(portfolioField(), { target: { value: "PF-BANK" } });
  fireEvent.click(save());
  await waitFor(() => expect(sent).toHaveLength(1));
  expect(sent[0].body).toEqual({ name: "Clinic", description: "", project_id: null, portfolio_id: "PF-BANK" });
});

it("shows no chooser and sends no portfolio where there is none to choose", async () => {
  // A Super User of an organization without portfolios, and local mode: the form is unchanged.
  const bare = asApp(superUserAnswer([]), "organization_super_user");
  for (const who of [bare, undefined]) {
    const sent = serve();
    render(page(who));
    await openNewProject();
    expect(screen.queryByLabelText("Portfolio")).toBeNull();
    nameIt("Clinic");
    fireEvent.click(save());
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].body).toEqual({ name: "Clinic", description: "", project_id: null });
    cleanup();
  }
});

it("never offers a portfolio chooser for a feature or a release", async () => {
  serve();
  render(page(organizationUser));
  fireEvent.click(await screen.findByRole("tab", { name: "Features" }));
  fireEvent.click(screen.getByRole("button", { name: "New feature" }));
  await screen.findByRole("dialog", { name: "New feature" });
  expect(screen.queryByLabelText("Portfolio")).toBeNull();
});

// --- Edit and Delete ------------------------------------------------------------------------

const tabs = [
  ["Features", "Patients"],
  ["Releases", "v1"],
] as const;

it("offers Edit and Delete only to someone who holds projects.update and projects.delete", async () => {
  serve();
  render(page(projectMember));
  await screen.findByRole("button", { name: "Hospital" });
  expect(screen.queryByRole("button", { name: "Delete Hospital" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Edit project" })).toBeNull();
  // Viewing and the rest of the page are unchanged.
  expect(screen.getAllByRole("button", { name: "Generate" })).toHaveLength(2);
  for (const [tab, record] of tabs) {
    fireEvent.click(screen.getByRole("tab", { name: tab }));
    const panel = within(screen.getByRole("tabpanel"));
    expect(panel.getByText(record)).toBeTruthy();
    expect(panel.queryByRole("button", { name: "Edit " + record })).toBeNull();
    expect(panel.queryByRole("button", { name: "Delete " + record })).toBeNull();
    // With no action left there is no empty column either.
    expect(panel.queryByRole("columnheader", { name: "Actions" })).toBeNull();
  }
  cleanup();

  render(page(superUser));
  await screen.findByRole("button", { name: "Hospital" });
  expect(screen.getByRole("button", { name: "Delete Hospital" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Edit project" }));
  // The edit form offers Delete as well.
  const form = within(screen.getByRole("dialog", { name: "Edit project" }));
  expect(form.getByRole("button", { name: "Delete project" })).toBeTruthy();
  fireEvent.click(form.getByRole("button", { name: "Cancel" }));
  for (const [tab, record] of tabs) {
    fireEvent.click(screen.getByRole("tab", { name: tab }));
    const panel = within(screen.getByRole("tabpanel"));
    expect(panel.getByRole("button", { name: "Edit " + record })).toBeTruthy();
    expect(panel.getByRole("button", { name: "Delete " + record })).toBeTruthy();
    expect(panel.getByRole("columnheader", { name: "Actions" })).toBeTruthy();
  }
});

it("offers Edit but not Delete to someone who holds projects.update without projects.delete", async () => {
  serve();
  render(page(portfolioOwner));
  await screen.findByRole("button", { name: "Hospital" });
  expect(screen.queryByRole("button", { name: "Delete Hospital" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Edit project" }));
  const form = within(screen.getByRole("dialog", { name: "Edit project" }));
  expect(form.getByRole("button", { name: "Save" })).toBeTruthy();
  // Delete is not offered inside the edit form either: the server would refuse it.
  expect(form.queryByRole("button", { name: "Delete project" })).toBeNull();
  fireEvent.click(form.getByRole("button", { name: "Cancel" }));
  for (const [tab, record] of tabs) {
    fireEvent.click(screen.getByRole("tab", { name: tab }));
    const panel = within(screen.getByRole("tabpanel"));
    expect(panel.getByRole("button", { name: "Edit " + record })).toBeTruthy();
    expect(panel.queryByRole("button", { name: "Delete " + record })).toBeNull();
  }
});

it("keeps every Edit and Delete for a page no workspace limits", async () => {
  serve();
  render(page());
  await screen.findByRole("button", { name: "Hospital" });
  expect(screen.getByRole("button", { name: "Delete Hospital" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Edit project" }));
  expect(within(screen.getByRole("dialog", { name: "Edit project" })).getByRole("button", { name: "Delete project" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  fireEvent.click(screen.getByRole("tab", { name: "Features" }));
  const panel = within(screen.getByRole("tabpanel"));
  expect(panel.getByRole("button", { name: "Edit Patients" })).toBeTruthy();
  expect(panel.getByRole("button", { name: "Delete Patients" })).toBeTruthy();
});

it("offers the picker's Edit, and the Delete inside it, only to someone who holds the permissions", async () => {
  serve();
  const chosen = { ...emptyContext, project_id: "p" };
  const picker = (who?: Who) => <ContextPicker value={chosen} onChange={() => {}} manage {...who} />;
  const editButton = () => screen.queryByRole("button", { name: "Edit project" });
  const openEdit = async () => {
    await screen.findByRole("option", { name: "Hospital" });
    fireEvent.click(screen.getByRole("button", { name: "Edit project" }));
    return within(screen.getByRole("dialog", { name: "Edit project" }));
  };

  render(picker(projectMember));
  await screen.findByRole("option", { name: "Hospital" });
  expect(editButton()).toBeNull();
  // Nothing else about the picker changes: the selectors and the context state remain.
  for (const label of ["Select Project", "Select Feature", "Select Release"]) expect(screen.getByLabelText(label)).toBeTruthy();
  expect(screen.getByText("Select a feature and release")).toBeTruthy();
  cleanup();

  render(picker(portfolioOwner));
  expect((await openEdit()).queryByRole("button", { name: "Delete project" })).toBeNull();
  cleanup();

  render(picker(superUser));
  expect((await openEdit()).getByRole("button", { name: "Delete project" })).toBeTruthy();
  cleanup();

  render(picker());
  expect((await openEdit()).getByRole("button", { name: "Delete project" })).toBeTruthy();
});
