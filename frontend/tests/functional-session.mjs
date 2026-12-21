// The one-click button on the Organization Control Center, used in a real browser against a real API and
// the real worker. The application under test is broken in two places on purpose by the backend test.
// The first session runs to the end and is reported; the second is stopped.
// Started by backend/tests/test_functional_session_browser.py.
import assert from "node:assert/strict";
import { copyFileSync, readFileSync } from "node:fs";
import path from "node:path";
import { chromium, expect as baseExpect } from "@playwright/test";

const expect = baseExpect.configure({ timeout: 30000 });
const url = process.argv[2];
const shots = process.env.STUDIO_TEST_EVIDENCE;
const password = process.env.STUDIO_TEST_PASSWORD;
assert.ok(url && password, "started by the backend test only");
assert.ok(["127.0.0.1", "localhost"].includes(new URL(url).hostname), "only a loopback application");

const browser = await chromium.launch({ channel: process.env.STUDIO_BROWSER_CHANNEL || "msedge" });
const context = await browser.newContext({ viewport: { width: 1360, height: 900 }, acceptDownloads: true });
const problems = [];
let page = await context.newPage();
page.setDefaultTimeout(30000);
page.on("pageerror", (e) => problems.push(e.message));
page.on("response", (r) => {
  if (r.status() >= 500) problems.push(`${r.status()} ${new URL(r.url()).pathname}`);
});
const shot = async (name, target = page) => {
  if (shots) await target.screenshot({ path: path.join(shots, name + ".png"), animations: "disabled", ...(target === page ? { fullPage: true } : {}) });
};
const region = (name) => page.getByRole("region", { name, exact: true });
const panel = () => region("Functional testing");
const results = () => page.getByRole("region", { name: /^Results/ });
const runButton = () => panel().getByRole("button", { name: "Run Functional Testing" });
const stopButton = () => panel().getByRole("button", { name: "Stop Test" });
// A phone: nothing scrolls sideways, no table spills out of its panel, and the buttons leave the words room.
const fitsPhone = async (name) => {
  const desktop = page.viewportSize();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  expect(await results().evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(1);
  const words = await panel().getByText("Runs every test against a throwaway copy").boundingBox();
  assert.ok(words.width >= 200, `the description is squeezed into ${Math.round(words.width)}px`);
  for (const control of [runButton(), panel().getByRole("link", { name: "Download PDF Report" })]) {
    const box = await control.boundingBox();
    assert.ok(box.x + box.width <= 390, "a button runs off the screen");
    assert.ok(box.y >= words.y + words.height || box.x >= words.x + words.width, "a button covers the description");
  }
  await shot(name);
  await page.setViewportSize(desktop);
};
const pictureShown = async () => {
  const frame = region("Live preview").getByRole("img");
  await expect.poll(() => frame.evaluate((img) => img.complete && img.naturalWidth > 0).catch(() => false), { timeout: 90000 }).toBe(true);
  return frame;
};

try {
  await page.goto(url);
  await page.getByRole("textbox", { name: "Email" }).fill("su@example.test");
  await page.getByRole("textbox", { name: "Password" }).fill(password);
  await page.getByRole("button", { name: "Sign In", exact: true }).click();
  await page.getByRole("heading", { name: "Organization Control Center", level: 1 }).waitFor();
  // The testing session lives in the Functional Testing workspace, reached from the dashboard.
  const openWorkspace = async (tab) => {
    await tab.getByRole("button", { name: "Functional Testing" }).first().click();
    await tab.getByRole("region", { name: "Functional testing", exact: true }).waitFor();
  };
  await openWorkspace(page);

  if (process.env.STUDIO_EXPLORE) {
    // Two modes, plainly apart; autonomous is offered first and nothing has to be typed or chosen.
    const modes = panel().getByRole("group", { name: "Testing mode" });
    const autonomous = modes.getByRole("button", { name: "Autonomous AI Testing" });
    const regression = modes.getByRole("button", { name: "Regression Testing" });
    await expect(autonomous).toHaveAttribute("aria-pressed", "true");
    await expect(regression).toHaveAttribute("aria-pressed", "false");
    await expect(panel().locator("select, input, textarea")).toHaveCount(0);
    await regression.click();
    await expect(panel()).toContainText("registered scenarios, the same way each time.");
    await autonomous.click();
    await expect(panel()).toContainText("model spend is capped at $0.10 per run");
    await shot("explore-1-ready");

    // One click: the agent's own browser is shown, with its pointer, what it is doing and what it saw.
    await runButton().click();
    await expect(panel().getByRole("button", { name: "Stop Testing" })).toBeVisible();
    await expect(panel().getByRole("progressbar")).toHaveCount(0);
    const exploration = region("Autonomous AI Testing");
    await expect(exploration).toContainText("features discovered", { timeout: 90000 });
    await pictureShown();
    await expect(region("Live preview").locator(".ft-cursor")).toBeVisible({ timeout: 90000 });
    await expect(region("Diagnostics").getByRole("cell", { name: /\/api\// }).first()).toBeVisible({ timeout: 90000 });
    for (const term of ["Page", "Feature", "Objective", "Action", "Expected", "Observed"])
      await expect(exploration.locator("dl.ft-now dt", { hasText: term }).first()).toBeVisible();
    await shot("explore-2-running");

    await expect(panel().getByRole("link", { name: "Download PDF Report" })).toBeVisible({ timeout: 300000 });
    await expect(exploration).toContainText("Model budget reached.");
    await expect(exploration).toContainText("0 confirmed");
    await expect(exploration).toContainText("Coverage is partial.");
    await expect(exploration).toContainText("discovered features were not tested");
    await shot("explore-3-finished");

    const download = page.waitForEvent("download");
    await panel().getByRole("link", { name: "Download PDF Report" }).click();
    const file = await (await download).path();
    assert.equal(readFileSync(file).subarray(0, 5).toString(), "%PDF-");
    if (shots) copyFileSync(file, path.join(shots, "explore-report.pdf"));
    assert.deepEqual(problems, []);
  } else {
  // Ready: one button, and nothing to choose or type.
  await expect(panel()).toContainText("No test has run yet. 6 scenarios are ready to run.");
  await expect(runButton()).toBeEnabled();
  await expect(panel().locator("select, input, textarea")).toHaveCount(0);
  await shot("1-ready");

  // One click starts everything and shows the run's own browser, with its pointer and diagnostics.
  await runButton().click();
  await expect(stopButton()).toBeVisible();
  await expect(runButton()).toHaveCount(0);
  await expect(panel()).toContainText("Testing now:", { timeout: 90000 });
  await expect(panel().getByRole("progressbar", { name: "Execution progress" })).toBeVisible();
  await pictureShown();
  await expect(region("Live preview").locator(".ft-cursor")).toBeVisible({ timeout: 60000 });
  await expect(region("Diagnostics").getByRole("cell", { name: /\/api\// }).first()).toBeVisible();
  for (const tab of ["Console", "Elements", "Network"]) await region("Diagnostics").getByRole("tab", { name: new RegExp("^" + tab) }).click();
  await shot("2-running");

  // Another tab of the same signed-in person sees the same session and cannot start a second one.
  const second = await context.newPage();
  await second.goto(url);
  await openWorkspace(second);
  const elsewhere = second.getByRole("region", { name: "Functional testing", exact: true });
  await expect(elsewhere.getByRole("button", { name: "Stop Test" })).toBeVisible({ timeout: 60000 });
  await expect(elsewhere.getByRole("button", { name: "Run Functional Testing" })).toHaveCount(0);
  await second.close();

  // A failure is reported as soon as its scenario ends, while the rest still run.
  const bugs = results().getByRole("list", { name: "Detected bugs" });
  await expect(region("Live preview")).toBeVisible();
  await expect(bugs).toBeVisible({ timeout: 420000 });
  await shot("3-first-finding");

  const report = panel().getByRole("link", { name: "Download PDF Report" });
  await expect(report).toBeVisible({ timeout: 600000 });
  await expect(panel()).toContainText("4 passed, 2 failed, 0 blocked of 6 scenarios.");
  await expect(panel().getByRole("progressbar", { name: "Execution progress" })).toHaveJSProperty("value", 6);
  await expect(region("Live preview")).toHaveCount(0);
  await expect(bugs.locator(":scope > li")).toHaveCount(2);
  const allowed = bugs.locator(":scope > li").first();
  await expect(allowed).toContainText("Critical");
  await expect(allowed).toContainText("A request that must be refused was allowed: POST /api/requirements/");
  await expect(allowed).toContainText("A person without decision authority cannot approve or reject.");
  const broken = bugs.locator(":scope > li").nth(1);
  await expect(broken).toContainText("Server error 500 on POST /api/test-design/scenarios");
  await expect(broken).toContainText("Injected test fault.");
  await expect(broken).toContainText("The server failed");
  await allowed.locator("summary").click();
  const picture = allowed.getByRole("img").first();
  await picture.scrollIntoViewIfNeeded();
  await expect.poll(() => picture.evaluate((img) => img.complete && img.naturalWidth > 0)).toBe(true);
  await shot("4-finished");
  await shot("4a-findings", bugs);
  await fitsPhone("4b-findings-narrow");

  // The developer tools of any scenario can be read afterwards.
  await results().getByRole("button", { name: "Diagnostics of Test scenario and test case management" }).click();
  await expect(region("Diagnostics").getByRole("cell", { name: /\/api\/test-design\/scenarios/ }).first()).toBeVisible();
  await results().getByText("What these tests did not cover").click();
  await expect(results()).toContainText("Real model inference");
  await shot("5-diagnostics-and-gaps");

  // One report for the whole session.
  const download = page.waitForEvent("download");
  await report.click();
  const saved = await download;
  assert.match(saved.suggestedFilename(), /^functional-testing-report-FTS-[0-9a-f]{32}\.pdf$/);
  const file = await saved.path();
  assert.equal(readFileSync(file).subarray(0, 5).toString(), "%PDF-");
  if (shots) copyFileSync(file, path.join(shots, "session-report.pdf"));

  // The person is still signed in, and the result is still there after a reload.
  await page.reload();
  await openWorkspace(page);
  await expect(panel()).toContainText("4 passed, 2 failed, 0 blocked of 6 scenarios.", { timeout: 60000 });

  // Stop Test ends the whole session.
  await runButton().click();
  await expect(stopButton()).toBeVisible();
  await pictureShown();
  await stopButton().click();
  await expect(panel()).toContainText("Stopped by SU:", { timeout: 120000 });
  await expect(panel()).toContainText("not completed of 6 scenarios.");
  await expect(results().getByRole("table").first().getByText("Not run").first()).toBeVisible();
  await expect(runButton()).toBeEnabled();
  await results().getByText("Earlier sessions").click();
  await expect(results().getByRole("link", { name: "PDF report", exact: true })).toHaveCount(1);
  await shot("6-stopped");

  await fitsPhone("7-narrow");
  assert.deepEqual(problems, []);
  }
} catch (error) {
  await shot("failure").catch(() => {});
  throw error;
} finally {
  await browser.close();
}
