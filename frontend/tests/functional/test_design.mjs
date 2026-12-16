// Test scenario and test case management: written by a Quality Engineer, approved by a Reviewer.
import { api, assert, expect, go, join, note, run, shot, signIn, step } from "./harness.mjs";

const SCENARIO = "Renewal of an active loan";
const CASE = "Renew one active loan";

await run(async () => {
  const engineer = await join("quality_engineer");
  const reviewer = await join("reviewer");
  const row = (page, title) => page.getByRole("row").filter({ hasText: title });
  const items = async (page, kind) => {
    const project = (await api(page, "GET", "/catalog/projects")).body[0].project_id;
    return { project, rows: (await api(page, "GET", `/test-design/${kind}?project_id=${project}`)).body };
  };

  await step("engineer_writes_scenario", "The engineer writes a scenario for AC-1", "quality_engineer", async () => {
    await signIn(engineer, "quality_engineer@example.test");
    await go(engineer, "Test scenarios");
    await engineer.getByRole("button", { name: "New scenario" }).click();
    const form = engineer.getByRole("alertdialog", { name: "New test scenario" });
    await expect(form.getByLabel("Approved requirement").locator("option")).toContainText(["Renew borrowed books"]);
    await form.getByLabel("Title").fill(SCENARIO);
    await form.getByLabel("Objective").fill("A member renews and sees the new due date.");
    await form.getByLabel(/AC-1/).check();
    await form.getByRole("button", { name: "Save" }).click();
    await expect(row(engineer, SCENARIO)).toContainText(/draft/i);
    await shot("quality_engineer", "scenario");
  });

  await step("engineer_writes_case", "The engineer writes a case under it", "quality_engineer", async () => {
    await go(engineer, "Test cases");
    await engineer.getByRole("button", { name: "New case" }).click();
    const form = engineer.getByRole("alertdialog", { name: "New test case" });
    await form.getByLabel("Title").fill(CASE);
    await form.getByLabel("Step 1 action").fill("Open the loan and select renew");
    await form.getByLabel("Step 1 expected").fill("The loan is renewed");
    await form.getByLabel("Expected result").fill("The loan shows a new due date.");
    await form.getByRole("button", { name: "Save" }).click();
    await expect(row(engineer, CASE)).toContainText("AC-1");
    await shot("quality_engineer", "case");
  });

  await step("engineer_edits_case", "The engineer changes the expected result", "quality_engineer", async () => {
    await row(engineer, CASE).getByRole("button", { name: "Edit", exact: true }).click();
    const form = engineer.getByRole("alertdialog");
    await form.getByLabel("Expected result").fill("The loan shows a due date two weeks later.");
    await form.getByRole("button", { name: "Save" }).click();
    await form.waitFor({ state: "hidden" });
    const { rows } = await items(engineer, "cases");
    assert.equal(rows[0].expected_result, "The loan shows a due date two weeks later.");
    assert.equal(rows[0].version, 2);
    await shot("quality_engineer", "edited");
  });

  await step("engineer_submits_for_review", "Both are submitted and locked", "quality_engineer", async () => {
    await row(engineer, CASE).getByRole("button", { name: "Submit" }).click();
    await expect(row(engineer, CASE)).toContainText(/in.review/i);
    await go(engineer, "Test scenarios");
    await row(engineer, SCENARIO).getByRole("button", { name: "Submit" }).click();
    await expect(row(engineer, SCENARIO)).toContainText(/in.review/i);
    await expect(row(engineer, SCENARIO).getByRole("button", { name: "Edit", exact: true })).toHaveCount(0);
    await shot("quality_engineer", "submitted");
  });

  await step("engineer_cannot_approve", "The author is refused approval", "quality_engineer", async () => {
    await expect(row(engineer, SCENARIO).getByRole("button", { name: "Approve" })).toHaveCount(0);
    for (const [kind, id] of [["scenarios", "scenario_id"], ["cases", "case_id"]]) {
      const { project, rows } = await items(engineer, kind);
      const answer = await api(engineer, "POST", `/test-design/${kind}/${rows[0][id]}/decision?project_id=${project}`,
        { decision: "approve", note: "", version: rows[0].version, sequence: rows[0].sequence });
      assert.equal(answer.status, 403, `${kind} approval answered ${answer.status}`);
    }
    note("No Approve button, and both approval requests answered 403.");
    await shot("quality_engineer", "no-approval");
  });

  const approve = async (title) => {
    await row(reviewer, title).getByRole("button", { name: "Approve", exact: true }).click();
    await reviewer.getByRole("alertdialog").getByRole("button", { name: "Approve", exact: true }).click();
  };

  await step("case_waits_for_its_scenario", "The case cannot be approved first", "reviewer", async () => {
    await signIn(reviewer, "reviewer@example.test");
    await go(reviewer, "Test artifacts");
    await approve(CASE);
    await expect(reviewer.getByRole("alert")).toContainText("Approve the scenario before approving its cases.");
    assert.equal((await items(reviewer, "cases")).rows[0].status, "in_review");
    await shot("reviewer", "case-refused");
  });

  await step("reviewer_approves_both", "The reviewer approves the scenario, then the case", "reviewer", async () => {
    await approve(SCENARIO);
    await expect.poll(async () => (await items(reviewer, "scenarios")).rows[0].status).toBe("approved");
    await approve(CASE);
    await expect.poll(async () => (await items(reviewer, "cases")).rows[0].status).toBe("approved");
    await shot("reviewer", "approved");
  });

  await step("coverage_counts_the_approved_case", "Coverage counts the approved case", "quality_engineer", async () => {
    await go(engineer, "Coverage and gaps");
    const metrics = engineer.getByRole("region", { name: "Coverage metrics" });
    await expect(metrics).toContainText("Criteria with an approved case100%");
    await shot("quality_engineer", "coverage");
    await go(engineer, "Traceability");
    await expect(row(engineer, "AC-1")).toContainText("Approved case");
    await shot("quality_engineer", "traceability");
  });
});
