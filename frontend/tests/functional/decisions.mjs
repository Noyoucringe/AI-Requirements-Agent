// Requirement approval and rejection: who may decide, what a decision records, what it freezes.
import { api, assert, expect, go, join, note, run, shot, signIn, step } from "./harness.mjs";

const APPROVE = "Renew borrowed books";
const REJECT = "Reserve a borrowed book";
const REASON = "No lending policy owner is named.";

await run(async () => {
  const analyst = await join("business_analyst");
  const reviewer = await join("reviewer");
  const detail = reviewer.locator(".detail").first();

  const chooseProject = async (page) => {
    const project = page.locator('select[aria-label="Select Project"]:visible');
    await expect(project.locator("option")).toContainText(["Library Catalogue"]);
    await project.selectOption({ label: "Library Catalogue" });
  };
  const open = async (title) => {
    await reviewer.getByRole("region", { name: "Requirements", exact: true }).getByText(title, { exact: true }).click();
    await expect(detail.getByRole("heading", { name: title, exact: true, level: 2 })).toBeVisible();
  };
  const rows = async (page) => {
    const projects = (await api(page, "GET", "/catalog/projects")).body;
    const found = (await api(page, "GET", `/requirements?project_id=${projects[0].project_id}`)).body;
    return Object.fromEntries(found.map((row) => [row.title, row]));
  };
  const decide = (page, row, status, extra) =>
    api(page, "POST", `/requirements/${row.requirement_id}/decision?project_id=${row.project_id}`,
      { status, version: row.version, sequence: row.sequence, expected_status: row.status, ...extra });

  await step("analyst_cannot_decide", "The analyst is refused both decisions", "business_analyst", async () => {
    await signIn(analyst, "business_analyst@example.test");
    const row = (await rows(analyst))[APPROVE];
    const approved = await decide(analyst, row, "approved");
    const rejected = await decide(analyst, row, "rejected", { reason: "Not mine to say." });
    assert.deepEqual([approved.status, rejected.status], [403, 403]);
    assert.equal((await rows(analyst))[APPROVE].status, "pending");
    note("Approve and reject both answered 403; still pending.");
    await shot("business_analyst", "refused");
  });

  await step("rejection_needs_a_reason", "A rejection cannot be confirmed without a reason", "reviewer", async () => {
    await signIn(reviewer, "reviewer@example.test");
    await go(reviewer, "Review workspace");
    await chooseProject(reviewer);
    const analysis = reviewer.locator("#analysis-picker:visible");
    await expect(analysis.locator("option").nth(1)).toBeAttached();
    await analysis.selectOption({ index: 1 });
    await open(REJECT);
    await detail.getByRole("button", { name: "Reject", exact: true }).click();
    const dialog = reviewer.getByRole("alertdialog", { name: "Reject requirement?" });
    await expect(dialog.getByRole("button", { name: "Reject requirement" })).toBeDisabled();
    await shot("reviewer", "reason-required");
  });

  await step("reviewer_rejects", "The reviewer rejects with a reason", "reviewer", async () => {
    const dialog = reviewer.getByRole("alertdialog", { name: "Reject requirement?" });
    await dialog.getByLabel("Reason for rejection").fill(REASON);
    await dialog.getByRole("button", { name: "Reject requirement" }).click();
    await dialog.waitFor({ state: "hidden" });
    await expect.poll(async () => (await rows(reviewer))[REJECT].status).toBe("rejected");
    await shot("reviewer", "rejected");
  });

  await step("reviewer_approves", "The reviewer approves the other requirement", "reviewer", async () => {
    await open(APPROVE);
    await detail.getByRole("button", { name: "Approve", exact: true }).click();
    await expect(detail.locator(".dt-head .st").first()).toContainText(/approved/i);
    await shot("reviewer", "approved");
  });

  await step("approved_requirement_is_frozen", "The approved requirement cannot be edited or re-decided", "reviewer", async () => {
    await expect(detail.getByRole("button", { name: "Rewrite", exact: true })).toHaveCount(0);
    await expect(detail.getByRole("button", { name: "Reject", exact: true })).toBeDisabled();
    const row = (await rows(analyst))[APPROVE];
    const content = Object.fromEntries(
      ["title", "description", "acceptance_criteria", "clarification_notes", "template"].map((key) => [key, row[key]]));
    const edited = await api(analyst, "POST", `/requirements/${row.requirement_id}/revision?project_id=${row.project_id}`,
      { version: row.version, sequence: row.sequence, expected_status: row.status, content: { ...content, title: "Changed" } });
    assert.equal(edited.status, 409, `editing answered ${edited.status}`);
    const redecided = await decide(reviewer, row, "rejected", { reason: "Changed my mind." });
    assert.equal(redecided.status, 409, `rejecting answered ${redecided.status}`);
    note("Editing and rejecting an approved requirement both answered 409.");
    await shot("reviewer", "frozen");
  });

  await step("analyst_sees_the_outcomes", "The analyst sees both outcomes and the reason", "business_analyst", async () => {
    await analyst.reload();
    for (const [nav, title] of [["Rejected requirements", REJECT], ["Approved requirements", APPROVE]]) {
      await go(analyst, nav);
      await chooseProject(analyst);
      const table = analyst.locator(".tbl:visible tbody tr");
      await expect(table).toHaveCount(1);
      await expect(table).toContainText(title);
      await table.getByRole("button", { name: title }).click();
      const drawer = analyst.getByRole("dialog").first();
      if (title === REJECT) await expect(drawer).toContainText(REASON);
      else await expect(drawer.getByRole("button", { name: "Approve", exact: true })).toHaveCount(0);
      await shot("business_analyst", title === REJECT ? "rejected-view" : "approved-view");
      await analyst.keyboard.press("Escape");
      await drawer.waitFor({ state: "hidden" });
    }
  });
});
