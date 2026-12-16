// The Run screen, used by a Quality Engineer in a real browser against a real API: plan, review,
// start, watch, read the evidence, and be refused an unsupported instruction. The planning model is
// the loopback mock. Started by backend/tests/test_functional_testing.py.
import assert from "node:assert/strict";
import path from "node:path";
import { chromium, expect as baseExpect } from "@playwright/test";

const expect = baseExpect.configure({ timeout: 20000 });
const url = process.argv[2];
const shots = process.env.STUDIO_TEST_EVIDENCE;
const password = process.env.STUDIO_TEST_PASSWORD;
assert.ok(url && password, "started by the backend test only");
assert.ok(["127.0.0.1", "localhost"].includes(new URL(url).hostname), "only a loopback application");

const browser = await chromium.launch({ channel: process.env.STUDIO_BROWSER_CHANNEL || "msedge" });
const page = await (await browser.newContext({ viewport: { width: 1360, height: 900 } })).newPage();
page.setDefaultTimeout(20000);
const problems = [];
page.on("pageerror", (e) => problems.push(e.message));
page.on("response", (r) => {
  if (r.status() >= 500) problems.push(`${r.status()} ${new URL(r.url()).pathname}`);
});
const shot = (name) =>
  shots ? page.screenshot({ path: path.join(shots, name + ".png"), fullPage: true, animations: "disabled" }) : null;

try {
  await page.goto(url);
  await page.getByRole("textbox", { name: "Email" }).fill("qe@example.test");
  await page.getByRole("textbox", { name: "Password" }).fill(password);
  await page.getByRole("button", { name: "Sign In", exact: true }).click();
  await page.getByRole("button", { name: "Functional tests" }).click();
  await page.getByRole("heading", { name: "Functional tests" }).waitFor();
  // Only the engineer's own project is offered.
  const form = page.getByRole("region", { name: "New test" });
  await expect(form.getByLabel("Project").locator("option")).toHaveText(["Project A1"]);

  const instruction = page.getByLabel("What should be tested?");
  await instruction.fill("Check that a new colleague has no access until a role is assigned");
  await page.getByRole("button", { name: "Create plan" }).click();
  const plan = page.getByRole("region", { name: "Plan for review" });
  await expect(plan).toContainText("Multi-user onboarding");
  await expect(plan).toContainText("Nothing runs until you start it.");
  await expect(page.getByRole("table", { name: "Previous functional test runs" })).toHaveCount(0);
  await shot("1-plan");

  await plan.getByRole("button", { name: "Start run" }).click();
  const report = page.getByRole("region", { name: "Multi-user onboarding" });
  await expect(report.getByRole("button", { name: "Stop run" })).toBeVisible();
  await expect
    .poll(async () => Number(await report.getByRole("progressbar").getAttribute("aria-valuenow")), { timeout: 120000 })
    .toBeGreaterThan(0);
  await shot("2-running");

  await expect(report.getByRole("table", { name: "Acceptance criteria results" })).toBeVisible({ timeout: 240000 });
  await expect(report).toContainText("Passed");
  await expect(report).toContainText("11 of 11 steps");
  await expect(report.getByRole("button", { name: "Stop run" })).toHaveCount(0);
  await expect(report.getByRole("link", { name: "summary.json" })).toBeVisible();
  const picture = report.getByRole("img").first();
  await picture.scrollIntoViewIfNeeded();
  await expect.poll(() => picture.evaluate((img) => img.complete && img.naturalWidth > 0)).toBe(true);
  await shot("3-report");

  await instruction.fill("Test payment refunds");
  await page.getByRole("button", { name: "Create plan" }).click();
  const blocked = page.getByRole("region", { name: "Blocked" });
  await expect(blocked).toContainText("Not supported");
  await expect(blocked).toContainText("payment refunds");
  await expect(page.getByRole("button", { name: "Start run" })).toHaveCount(0);
  await shot("4-blocked");

  // A phone-width screen keeps the page usable.
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await shot("5-narrow");
  assert.deepEqual(problems, []);
} catch (error) {
  await shot("failure");
  throw error;
} finally {
  await browser.close();
}
