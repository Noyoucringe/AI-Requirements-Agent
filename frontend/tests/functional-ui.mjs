// The Functional Testing page, used in a real browser against a real API and the real worker: a
// Quality Engineer plans and runs a test that passes, one that fails (the server breaks that run's
// application on purpose) and one they stop, and is refused an unsupported instruction; a Reviewer
// reviews the failure; a QCoE Leader reads the report. The planning model is the loopback mock.
// Started by backend/tests/test_functional_testing.py.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { chromium, expect as baseExpect } from "@playwright/test";

const expect = baseExpect.configure({ timeout: 20000 });
const url = process.argv[2];
const shots = process.env.STUDIO_TEST_EVIDENCE;
const password = process.env.STUDIO_TEST_PASSWORD;
assert.ok(url && password, "started by the backend test only");
assert.ok(["127.0.0.1", "localhost"].includes(new URL(url).hostname), "only a loopback application");

const browser = await chromium.launch({ channel: process.env.STUDIO_BROWSER_CHANNEL || "msedge" });
const problems = [];
let page;
const shot = (name) =>
  shots ? page.screenshot({ path: path.join(shots, name + ".png"), fullPage: true, animations: "disabled" }) : null;

/** A new person in their own browser context, on the plans-and-results section of the functional testing page. */
async function open(account) {
  page = await (await browser.newContext({ viewport: { width: 1360, height: 900 }, acceptDownloads: true })).newPage();
  page.setDefaultTimeout(20000);
  page.on("pageerror", (e) => problems.push(e.message));
  page.on("response", (r) => {
    if (r.status() >= 500) problems.push(`${r.status()} ${new URL(r.url()).pathname}`);
  });
  await page.goto(url);
  await page.getByRole("textbox", { name: "Email" }).fill(account);
  await page.getByRole("textbox", { name: "Password" }).fill(password);
  await page.getByRole("button", { name: "Sign In", exact: true }).click();
  // Every role has one "Functional Testing" entry in the sidebar (the dashboard has a button of the same name too). The
  // workspace keeps the plans, runs and results of this section collapsed below its application workflow.
  await page.locator("button.ni").and(page.getByRole("button", { name: "Functional Testing" })).click();
  await page.locator("summary").filter({ hasText: /Regression plans and run history|Results of functional tests/ }).click();
  await page.getByRole("heading", { name: "Functional testing", level: 1 }).waitFor();
}

const region = (name) => page.getByRole("region", { name, exact: true });
const report = () => region("Multi-user onboarding");
const history = () => region("Test execution history");
const steps = () => report().getByRole("progressbar").getAttribute("aria-valuenow").then(Number);

async function plan(text) {
  await page.getByLabel("What should be tested?").fill(text);
  await page.getByRole("button", { name: "Generate test plan" }).click();
}

/** Confirm the previewed plan and wait for the run to make progress. */
async function run() {
  await region("Plan for review").getByRole("button", { name: "Start test" }).click();
  await expect(report().getByRole("button", { name: "Stop test" })).toBeVisible();
  await expect.poll(steps, { timeout: 120000 }).toBeGreaterThan(0);
}

async function finished() {
  await expect(report().getByRole("table", { name: "Acceptance criteria results" })).toBeVisible({ timeout: 240000 });
  await expect(report().getByRole("button", { name: "Stop test" })).toHaveCount(0);
}

async function screenshotLoads() {
  const picture = report().getByRole("img").first();
  await picture.scrollIntoViewIfNeeded();
  await expect.poll(() => picture.evaluate((img) => img.complete && img.naturalWidth > 0)).toBe(true);
}

try {
  await open("qe@example.test");
  // Only the engineer's own project, and only an isolated environment, are offered.
  const form = region("New test");
  await expect(form.getByLabel("Project").locator("option")).toHaveText(["Project A1"]);
  await expect(form.getByLabel("Testing environment").locator("option")).toHaveText(["Isolated test copy on this server"]);
  await expect(form).toContainText("Planning spend");

  // A registered scenario can be chosen instead: planned without a model, and still only previewed.
  await form.getByLabel("Scenario").selectOption({ label: "Role-based access restrictions across all eight roles" });
  await expect(form.getByLabel("What should be tested?")).toHaveCount(0);
  await form.getByRole("button", { name: "Generate test plan" }).click();
  await expect(region("Plan for review")).toContainText("You chose this scenario. No model was asked.");
  await expect(region("Plan for review")).toContainText("ROL-AC11");
  await shot("chosen-scenario");
  await region("Plan for review").getByRole("button", { name: "Discard plan" }).click();
  await form.getByLabel("Scenario").selectOption("");

  // 1-3: instruction, plan, preview. Nothing has run.
  const onboarding = "Check that a new colleague has no access until a role is assigned";
  await plan(onboarding);
  await expect(region("Plan for review")).toContainText("Multi-user onboarding");
  await expect(region("Plan for review")).toContainText("Nothing runs until you confirm it.");
  await expect(history()).toContainText("No tests yet");
  await shot("1-plan");

  // 4-6: start, live progress, results, screenshots and traces. The preview shows the run's browser.
  await expect(form.getByLabel("Execution mode")).toHaveValue("live");
  await run();
  const live = region("Live preview");
  const frame = live.getByRole("img");
  await expect.poll(() => frame.evaluate((img) => img.complete && img.naturalWidth > 0).catch(() => false), { timeout: 60000 }).toBe(true);
  const first = await frame.getAttribute("src");
  await expect.poll(() => frame.getAttribute("src"), { timeout: 60000 }).not.toBe(first);
  await expect(live.locator(".ft-cursor")).toBeVisible({ timeout: 60000 });
  await expect(live).toContainText("Browser contexts:");
  await live.scrollIntoViewIfNeeded();
  await shot("2-running");
  await expect(region("Diagnostics")).toBeVisible();
  if (shots) await live.screenshot({ path: path.join(shots, "2-live-preview.png") });
  await finished();
  await expect(live).toHaveCount(0);
  const report_file = page.waitForEvent("download");
  await report().getByRole("link", { name: "Download PDF report" }).click();
  const saved = await report_file;
  assert.match(saved.suggestedFilename(), /^functional-test-report-FTR-[0-9a-f]{32}\.pdf$/);
  assert.equal(readFileSync(await saved.path()).subarray(0, 5).toString(), "%PDF-");
  await expect(report()).toContainText("11 of 11 steps");
  await expect(report().getByRole("link", { name: "summary.json" })).toBeVisible();
  await screenshotLoads();
  const download = page.waitForEvent("download");
  await report().getByRole("link", { name: "trace-colleague.zip" }).click();
  assert.equal((await download).suggestedFilename(), "trace-colleague.zip");
  await shot("3-passed");

  // 7: a run of a deliberately broken application fails, with its evidence.
  await plan(onboarding);
  await run();
  await finished();
  await expect(report()).toContainText("failed:");
  await expect(report().getByRole("link", { name: "trace-colleague.zip" })).toBeVisible();
  await screenshotLoads();
  await shot("4-failed");

  // What the developer tools saw in that run, and a model's suspicion only on request.
  const diagnostics = region("Diagnostics");
  await expect(diagnostics.getByRole("cell", { name: /\/api\// }).first()).toBeVisible();
  if (shots) await diagnostics.screenshot({ path: path.join(shots, "4a-network.png") });
  await diagnostics.getByRole("tab", { name: "Elements" }).click();
  await expect(diagnostics.getByText("Headings").first()).toBeVisible();
  if (shots) await diagnostics.screenshot({ path: path.join(shots, "4b-elements.png") });
  await diagnostics.getByRole("tab", { name: "Failure analysis" }).click();
  await diagnostics.getByRole("button", { name: "Investigate with the model" }).click();
  await expect(diagnostics).toContainText("unverified");
  if (shots) await diagnostics.screenshot({ path: path.join(shots, "4c-analysis.png") });
  await shot("4d-failed-with-analysis");

  // 8: cancellation keeps what had happened.
  await plan(onboarding);
  await run();
  await report().getByRole("button", { name: "Stop test" }).click();
  await expect(report()).toContainText("Stopped by QE before it finished.", { timeout: 90000 });
  await expect(report().getByRole("link", { name: "trace-super_user.zip" })).toBeVisible();
  await expect(report().getByRole("button", { name: "Stop test" })).toHaveCount(0);
  await shot("5-cancelled");

  // 9: an unsupported instruction is refused, with the reason, and cannot be run.
  await plan("Test payment refunds");
  await expect(region("Blocked")).toContainText("Not supported");
  await expect(region("Blocked")).toContainText("payment refunds");
  await expect(page.getByRole("button", { name: "Start test" })).toHaveCount(0);
  await shot("6-blocked");

  // History shows each outcome.
  for (const status of ["Passed", "Failed", "Cancelled", "Blocked"]) {
    await history().getByRole("button", { name: status, exact: true }).click();
    await expect(history().getByRole("table").locator("tbody tr")).toHaveCount(1);
    await expect(history().getByRole("table").locator("tbody tr")).toContainText(status);
  }
  await history().getByRole("button", { name: "All", exact: true }).click();
  await expect(history().getByRole("table").locator("tbody tr")).toHaveCount(4);
  await expect(region("Quality report")).toContainText("50%");
  await shot("7-history");

  // A phone-width screen keeps the page usable.
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await shot("8-narrow");

  // 10: a Reviewer reads and reviews, and cannot plan or run.
  await open("rev@example.test");
  await expect(history().getByRole("table").locator("tbody tr")).toHaveCount(4);
  await expect(page.getByLabel("What should be tested?")).toHaveCount(0);
  await history().getByRole("button", { name: "Failed", exact: true }).click();
  await history().getByRole("table").locator("tbody tr").getByRole("button").click();
  await finished();
  await screenshotLoads();
  await report().getByLabel("Decision").selectOption("needs_attention");
  await report().getByLabel("Comment").fill("Registration is refused; check the server setting.");
  await report().getByRole("button", { name: "Record review" }).click();
  await expect(report()).toContainText("Needs attention");
  await shot("9-review");

  // A QCoE Leader sees outcomes and reviews, and no evidence.
  await open("qcoe@example.test");
  await expect(region("Quality report")).toContainText("Project A1");
  await expect(region("Quality report")).toContainText("Needs attention");
  await expect(history()).toHaveCount(0);
  await expect(page.getByRole("link", { name: /trace|summary|log/ })).toHaveCount(0);
  await expect(region("Quality report").getByRole("img")).toHaveCount(0);
  await shot("10-report");
  assert.deepEqual(problems, []);
} catch (error) {
  await shot("failure");
  throw error;
} finally {
  await browser.close();
}
