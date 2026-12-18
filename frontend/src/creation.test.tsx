import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { canOffer, permissionsOf, type AccessMe, type Can, type Membership } from "./access/model";
import type { Prefs } from "./api";
import { ControlCenter } from "./ControlCenter";
import { Generate } from "./Generate";
import { ContextPicker, emptyContext, Projects, type Context } from "./Projects";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

// The Business Analyst's project preset as the server sends it (backend/app/rbac/permissions.py):
// it holds neither projects.create nor projects.update, so the server always refuses creation.
const ANALYST = [
  "projects.read", "discovery.read", "discovery.create", "discovery.generate", "discovery.promote",
  "requirements.read", "requirements.create", "requirements.edit", "requirements.import", "requirements.export",
  "requirements.submit_review", "requirements.rewrite", "requirements.reevaluate",
  "test_scenarios.read", "test_cases.read", "coverage.read", "traceability.read", "quality.read",
  "project_ask.use", "reports.read", "actions.read",
];
const SUPER_USER = [...ANALYST, "projects.create", "projects.update", "projects.activate", "portfolios.read"];
const MEMBER = ["projects.read", "requirements.read", "actions.read"];
const PROJECT_ADMIN = ["projects.read", "projects.update", "projects.activate"];

const person = (role: string, permissions: string[], scope: Membership["scope_type"]): AccessMe => ({
  account: { account_id: "ACC-1", name: "Synthetic Person" },
  organization: { organization_id: "ORG-1", name: "Synthetic Organization" },
  trusted: null,
  pending_access: false,
  migration_required: false,
  memberships: [
    { membership_id: "MEM-1", role_id: role, role_label: role, scope_type: scope, scope_id: "S1", scope_name: "Scope", permissions },
  ],
  personas: [],
  workspaces: [{ role_id: role, label: role }],
  workspace_role: role,
  capabilities: { organization: [], portfolios: [], projects: [] },
});
/** What the app hands a screen: derived from the server's answer for the person's role, as main.tsx does. */
const canAs = (role: string, permissions: string[], scope: Membership["scope_type"]): Can =>
  canOffer(permissionsOf(person(role, permissions, scope), role), true);

const analyst = canAs("business_analyst", ANALYST, "project");
const superUser = canAs("organization_super_user", SUPER_USER, "organization");
const projectMember = canAs("project_member", MEMBER, "project");
const projectAdmin = canAs("organization_user", PROJECT_ADMIN, "project");

const rows = {
  projects: [{ project_id: "p", name: "Hospital", description: "", counts: { features: 1, releases: 1 } }],
  features: [{ project_id: "p", feature_id: "f", name: "Patients", description: "" }],
  releases: [{ project_id: "p", release_id: "r", name: "v1", description: "" }],
};
function serve(over: Partial<Record<keyof typeof rows, unknown[]>> = {}) {
  const data = { ...rows, ...over };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url.includes("/access/me")) return Response.json({ pending_access: false, migration_required: false, memberships: [] });
      return Response.json(data[url.split("/").pop() as keyof typeof rows] ?? []);
    }),
  );
}
const chosen: Context = { ...emptyContext, project_id: "p" };
const newButtons = () => screen.queryAllByRole("button", { name: /^New (project|feature|release)$/ });

it("offers creation only for the permissions the person's role holds", () => {
  expect(analyst("projects.create")).toBe(false);
  expect(analyst("projects.update")).toBe(false);
  expect(analyst("discovery.generate")).toBe(true);
  expect(superUser("projects.create")).toBe(true);
  expect(superUser("projects.update")).toBe(true);
  // Without a workspace (local mode) nothing limits the screen: the server decides.
  expect(canOffer(new Set(), false)("projects.create")).toBe(true);
});

it("offers New project, feature and release in the picker only to someone who may create them", async () => {
  serve();
  const picker = (can?: Can) => <ContextPicker value={chosen} onChange={() => {}} create can={can} />;
  render(picker(superUser));
  await screen.findByRole("option", { name: "Hospital" });
  expect(newButtons().map((b) => b.textContent)).toEqual(["New project", "New feature", "New release"]);
  cleanup();

  render(picker(analyst));
  await screen.findByRole("option", { name: "Hospital" });
  expect(newButtons()).toHaveLength(0);
  // Nothing else about the picker changes: the three selectors and the context state remain.
  for (const label of ["Select Project", "Select Feature", "Select Release"]) expect(screen.getByLabelText(label)).toBeTruthy();
  expect(screen.getByText("Select a feature and release")).toBeTruthy();
  cleanup();

  // Features and releases are saved as an update of their project, so that right decides them.
  render(picker(projectAdmin));
  await screen.findByRole("option", { name: "Hospital" });
  expect(newButtons().map((b) => b.textContent)).toEqual(["New feature", "New release"]);
});

it("keeps every picker action for a screen no workspace limits", async () => {
  serve();
  render(<ContextPicker value={chosen} onChange={() => {}} create />);
  await screen.findByRole("option", { name: "Hospital" });
  expect(newButtons()).toHaveLength(3);
});

const prefs = { max_files: 2, max_file_mb: 1, max_total_mb: 2, provider_label: "Groq", model: "m", configured: true, local: false } as Prefs;
function Page({ can }: { can?: Can }) {
  const [ctx, setCtx] = useState(chosen);
  return <Generate prefs={prefs} context={ctx} onContext={setCtx} onReview={() => {}} onCreateProject={() => {}} can={can} />;
}

it("hides project, feature and release creation on the Generate page from a Business Analyst", async () => {
  serve();
  render(<Page can={analyst} />);
  await screen.findByRole("option", { name: "Hospital" });
  expect(screen.queryByRole("button", { name: "Create New Project" })).toBeNull();
  expect(newButtons()).toHaveLength(0);
  // The page still does its own job.
  expect(screen.getByRole("button", { name: "Generate Requirements" })).toBeTruthy();
  expect(screen.getByLabelText("Select Project")).toBeTruthy();
});

it("offers project, feature and release creation on the Generate page to someone who holds projects.create", async () => {
  serve();
  render(<Page can={superUser} />);
  await screen.findByRole("option", { name: "Hospital" });
  expect(screen.getByRole("button", { name: "Create New Project" })).toBeTruthy();
  expect(newButtons().map((b) => b.textContent)).toEqual(["New project", "New feature", "New release"]);
});

it("offers every Generate action unchanged for a screen no workspace limits", async () => {
  serve();
  render(<Page />);
  await screen.findByRole("option", { name: "Hospital" });
  expect(screen.getByRole("button", { name: "Create New Project" })).toBeTruthy();
  expect(newButtons()).toHaveLength(3);
});

function Projected({ can }: { can?: Can }) {
  return <Projects selected="p" onSelect={() => {}} onGenerate={() => {}} onReview={() => {}} can={can} />;
}

it("offers creation on the Projects page, its tabs and its empty state only to someone who may", async () => {
  serve({ features: [], releases: [] });
  render(<Projected can={superUser} />);
  await screen.findByRole("button", { name: "Hospital" });
  expect(screen.getByRole("button", { name: "Create New Project" })).toBeTruthy();
  fireEvent.click(screen.getByRole("tab", { name: "Features" }));
  expect(screen.getByRole("button", { name: "New feature" })).toBeTruthy();
  expect(screen.getByText("Create one to use it as generation context.")).toBeTruthy();
  fireEvent.click(screen.getByRole("tab", { name: "Releases" }));
  expect(screen.getByRole("button", { name: "New release" })).toBeTruthy();
  cleanup();

  render(<Projected can={projectMember} />);
  await screen.findByRole("button", { name: "Hospital" });
  expect(screen.queryByRole("button", { name: "Create New Project" })).toBeNull();
  fireEvent.click(screen.getByRole("tab", { name: "Features" }));
  expect(screen.queryByRole("button", { name: "New feature" })).toBeNull();
  expect(screen.getByText("Ask an administrator to add one.")).toBeTruthy();
  fireEvent.click(screen.getByRole("tab", { name: "Releases" }));
  expect(screen.queryByRole("button", { name: "New release" })).toBeNull();
  // Viewing and the rest of the page are unchanged.
  expect(screen.getByRole("heading", { name: "Releases" })).toBeTruthy();
});

it("shows the empty Projects page without a create button to someone who may not create projects", async () => {
  serve({ projects: [] });
  render(<Projected can={projectMember} />);
  await screen.findByText("No projects yet");
  expect(screen.queryByRole("button", { name: "Create New Project" })).toBeNull();
  expect(screen.getByText("Ask an administrator to create a project or to give you access to one.")).toBeTruthy();
  cleanup();

  render(<Projected can={superUser} />);
  await screen.findByText("No projects yet");
  expect(screen.getAllByRole("button", { name: "Create New Project" })).toHaveLength(2);
});

it("offers Create New Project on the Control Center, header and empty state, only to someone who may", async () => {
  serve({ projects: [] });
  const center = (can?: Can) => <ControlCenter go={() => {}} openProject={() => {}} startIn={() => {}} can={can} />;
  render(center(analyst));
  await screen.findByText("No projects yet");
  expect(screen.queryByRole("button", { name: "Create New Project" })).toBeNull();
  // The other quick actions stay.
  expect(screen.getByRole("button", { name: "Generate Requirements" })).toBeTruthy();
  cleanup();

  render(center(superUser));
  await screen.findByText("No projects yet");
  expect(screen.getAllByRole("button", { name: "Create New Project" })).toHaveLength(2);
});
