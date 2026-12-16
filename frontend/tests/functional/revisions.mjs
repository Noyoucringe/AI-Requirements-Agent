// Requirement creation, editing and revision history, as a Business Analyst.
import { api, assert, expect, go, join, note, run, shot, signIn, step } from "./harness.mjs";

await run(async () => {
  const page = await join("business_analyst");
  const detail = page.locator(".detail").first();
  const heading = (name) => detail.getByRole("heading", { name, exact: true, level: 2 });

  const openRegister = async () => {
    await go(page, "Requirements register");
    const project = page.locator('select[aria-label="Select Project"]:visible');
    await expect(project.locator("option")).toContainText(["Library Catalogue"]);
    await project.selectOption({ label: "Library Catalogue" });
    const analysis = page.locator("#analysis-picker:visible");
    await expect(analysis.locator("option").nth(1)).toBeAttached();
    await analysis.selectOption({ index: 1 });
  };

  const edit = async (title, description) => {
    await detail.getByRole("button", { name: "Rewrite", exact: true }).click();
    const drawer = page.getByRole("dialog", { name: "Rewrite requirement" });
    await drawer.getByLabel("Title", { exact: true }).fill(title);
    await drawer.getByLabel("Description", { exact: true }).fill(description);
    await drawer.getByRole("button", { name: "Save Revision" }).click();
    await drawer.waitFor({ state: "hidden" });
    await expect(heading(title)).toBeVisible();
  };

  const stored = async () => {
    const projects = (await api(page, "GET", "/catalog/projects")).body;
    const rows = (await api(page, "GET", `/requirements?project_id=${projects[0].project_id}`)).body;
    assert.equal(rows.length, 1, `${rows.length} requirements are stored`);
    return rows[0];
  };

  await step("analyst_creates_requirement", "The analyst generates a requirement from text", "business_analyst", async () => {
    await signIn(page, "business_analyst@example.test");
    await go(page, "Sources and generation");
    for (const [label, option] of [["Select Project", "Library Catalogue"], ["Select Feature", "Lending"], ["Select Release", "v1"]])
      await page.getByLabel(label).selectOption({ label: option });
    await page.getByLabel("Text context").fill("Members must renew books online.");
    await page.locator(".actionbar").getByRole("button", { name: "Generate Requirements" }).click();
    const review = page.locator(".run-panel").getByRole("button", { name: "Review requirements", exact: true });
    await review.waitFor({ timeout: 60000 });
    await shot("business_analyst", "generated");
  });

  await step("new_requirement_awaits_review", "The new requirement is version 1, pending review", "business_analyst", async () => {
    await openRegister();
    await expect(heading("Renew borrowed books")).toBeVisible();
    await expect(detail.locator(".dt-head")).toContainText("v1");
    await expect(detail.locator(".dt-head .st").first()).toContainText(/pending/i);
    await shot("business_analyst", "version-1");
  });

  await step("analyst_edits_requirement", "A saved edit makes version 2", "business_analyst", async () => {
    await edit("Renew a loan online", "A member renews a loan from the website.");
    await expect(detail.locator(".dt-head")).toContainText("v2");
    await expect(detail.locator(".dt-head .st").first()).toContainText(/pending/i);
    await shot("business_analyst", "version-2");
  });

  await step("analyst_edits_again", "A second edit makes version 3", "business_analyst", async () => {
    await edit("Renew an active loan online", "A member renews an active loan from the website.");
    await expect(detail.locator(".dt-head")).toContainText("v3");
    await page.reload();
    await openRegister();
    await expect(heading("Renew an active loan online")).toBeVisible();
    await expect(detail.locator(".dt-head")).toContainText("v3");
    note("Version 3 is still there after a reload.");
    await shot("business_analyst", "version-3");
  });

  await step("history_keeps_every_version", "The history shows every version with its content", "business_analyst", async () => {
    await detail.getByRole("button", { name: "History", exact: true }).click();
    const drawer = page.getByRole("dialog", { name: "Revision history" });
    for (const [version, title] of [[2, "Renew a loan online"], [3, "Renew an active loan online"]]) {
      const entry = drawer.getByRole("listitem").filter({ hasText: `v${version} · revised` });
      await expect(entry).toContainText(title);
    }
    await expect(drawer.getByRole("listitem").filter({ hasText: "v1 ·" }).first()).toBeVisible();
    await shot("business_analyst", "history");
    await drawer.getByRole("button", { name: "Close" }).click();
  });

  await step("edit_against_old_version_is_refused", "An edit based on version 1 is refused", "business_analyst", async () => {
    const row = await stored();
    const content = Object.fromEntries(
      ["title", "description", "acceptance_criteria", "clarification_notes", "template"].map((key) => [key, row[key]]));
    const answer = await api(page, "POST", `/requirements/${row.requirement_id}/revision?project_id=${row.project_id}`,
      { version: 1, sequence: 1, expected_status: "pending", content: { ...content, title: "Overwritten" } });
    assert.equal(answer.status, 409, `answered ${answer.status}`);
    const after = await stored();
    assert.deepEqual([after.version, after.title], [3, "Renew an active loan online"]);
    note("409; version 3 and its title are unchanged.");
    await shot("business_analyst", "unchanged");
  });
});
