// Role-based access restrictions across all eight roles. The expectations below are written out
// here on purpose: comparing the application with its own permission registry would prove nothing.
import { api, assert, expect, join, navigation, note, projectNames, run, shot, signIn, step, url } from "./harness.mjs";

const BOTH = ["Library Catalogue", "Member Loans"];
const ONE = ["Library Catalogue"];

// The requests only some roles may make, with a body that can change nothing: a forbidden caller is
// answered 403; an allowed one gets past authorization and is stopped by validation or a stale guard.
const PROBES = [
  ["create_portfolio", "POST", () => "/organization/portfolios", { probe: true }],
  ["change_ai_settings", "PUT", () => "/settings", { probe: true }],
  ["list_pending_users", "GET", () => "/access/pending", null],
  ["edit_requirement", "POST", (w) => `/requirements/${w.rid}/revision?project_id=${w.first}`, { probe: true }],
  ["approve_requirement", "POST", (w) => `/requirements/${w.rid}/decision?project_id=${w.first}`,
    { status: "approved", version: 999, sequence: 999, expected_status: "pending" }],
  ["write_test_scenario", "POST", (w) => `/test-design/scenarios?project_id=${w.first}`, { probe: true }],
  ["read_requirements", "GET", (w) => `/requirements?project_id=${w.first}`, null],
  ["read_other_project", "GET", (w) => `/requirements?project_id=${w.second}`, null],
];

const ADMIN = ["Pending users", "AI settings", "Portfolio board", "Security and audit"];

const ROLES = [
  { key: "organization_super_user", email: "su@example.test", label: "Organization Super User", projects: BOTH,
    shows: [...ADMIN, "Sources and generation", "Requirements register", "Test scenarios"], hides: [],
    may: ["create_portfolio", "change_ai_settings", "list_pending_users", "edit_requirement", "approve_requirement",
      "write_test_scenario", "read_requirements", "read_other_project"] },
  { key: "organization_user", label: "Organization User", projects: BOTH,
    shows: ["Delegated overview", "Assigned projects", "Project users"],
    hides: [...ADMIN, "Sources and generation", "Requirements register", "Test scenarios", "Organization structure"],
    may: [] },
  { key: "portfolio_owner", label: "Portfolio Owner", projects: BOTH,
    shows: ["My portfolio", "Assigned projects", "Portfolio users"],
    hides: [...ADMIN, "Sources and generation", "Requirements register", "Test scenarios"],
    may: ["read_requirements", "read_other_project"] },
  { key: "qcoe_leader", label: "QCoE Leader", projects: ONE,
    shows: ["Quality overview", "Requirement readiness", "Coverage intelligence"],
    hides: [...ADMIN, "Sources and generation", "Requirements register", "Users and roles", "User administration"],
    may: ["read_requirements"] },
  { key: "business_analyst", label: "Business Analyst", projects: ONE,
    shows: ["My workbench", "Sources and generation", "Requirements register"],
    hides: [...ADMIN, "Test scenarios", "Users and roles"],
    may: ["edit_requirement", "read_requirements"] },
  { key: "quality_engineer", label: "Quality Engineer", projects: ONE,
    shows: ["Test design overview", "Test scenarios", "Test cases"],
    hides: [...ADMIN, "Sources and generation", "Requirements register", "Users and roles"],
    may: ["write_test_scenario", "read_requirements"] },
  { key: "reviewer", label: "Reviewer", projects: ONE,
    shows: ["Review overview", "Review workspace", "Test artifacts"],
    hides: [...ADMIN, "Sources and generation", "Test scenarios", "Test cases", "Users and roles"],
    may: ["read_requirements"] },
  { key: "project_member", label: "Project Member", projects: ONE,
    shows: ["Project overview", "Requirements", "Test artifacts"],
    hides: [...ADMIN, "Sources and generation", "Requirements register", "Test scenarios", "Project users"],
    may: ["read_requirements"] },
];

await run(async () => {
  const visitor = await join("visitor");
  await step("signed_out_visitor_is_refused", "A signed-out visitor reaches nothing", "visitor", async () => {
    await visitor.goto(url);
    await visitor.getByRole("heading", { name: "Welcome back" }).waitFor();
    for (const route of ["/catalog/projects", "/access/me", "/settings", "/organization/structure"]) {
      const status = (await visitor.request.get(url + "/api" + route)).status();
      assert.equal(status, 401, `${route} answered ${status}`);
    }
    await shot("visitor", "sign-in");
  });

  const world = {};
  for (const role of ROLES) {
    const page = await join(role.key);
    await step(`${role.key}_access`, `${role.label}: workspace, projects and refused actions`, role.key, async () => {
      await signIn(page, role.email ?? `${role.key}@example.test`);
      const nav = navigation(page);
      await expect(page.getByText(role.label).first()).toBeVisible();
      assert.equal(await page.getByLabel("Switch workspace").count(), 0, "a workspace switcher is offered");
      for (const name of role.shows)
        await expect(nav.getByRole("button", { name, exact: true }), name).toBeEnabled();
      // A destination is either absent or shown as locked.
      for (const name of role.hides)
        await expect(nav.locator("button:not([aria-disabled])").getByText(name, { exact: true }), name).toHaveCount(0);

      assert.deepEqual(await projectNames(page), role.projects);
      if (!world.first) {
        const projects = (await api(page, "GET", "/catalog/projects")).body;
        world.first = projects.find((p) => p.name === BOTH[0]).project_id;
        world.second = projects.find((p) => p.name === BOTH[1]).project_id;
        world.rid = (await api(page, "GET", `/requirements?project_id=${world.first}`)).body[0].requirement_id;
      }
      const answers = [];
      for (const [name, method, route, body] of PROBES) {
        const { status } = await api(page, method, route(world), body);
        answers.push(`${name} ${status}`);
        if (role.may.includes(name))
          assert.ok([200, 409, 422].includes(status), `${name} should be allowed but answered ${status}`);
        else assert.ok([403, 404].includes(status), `${name} should be refused but answered ${status}`);
      }
      note(answers.join(", "));
      await shot(role.key, role.key);
    });
  }
});
