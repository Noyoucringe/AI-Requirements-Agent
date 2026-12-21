// The Functional Testing workspace and the access flow, used in a real browser against a real API and worker:
// a Business Analyst asks for access, the Super User approves it, the Business Analyst's workspace unlocks, and the
// Super User imports, approves and runs a smoke suite on an authorized application. Every screen is checked at desktop,
// tablet and phone widths, in light and dark, for sideways scrolling and for controls that run off the screen.
// Started by backend/tests/test_workspace_visual.py.
import assert from "node:assert/strict";
import path from "node:path";
import { chromium, expect as baseExpect } from "@playwright/test";

const expect = baseExpect.configure({ timeout: 30000 });
const [url, environmentId] = process.argv.slice(2);
const shots = process.env.STUDIO_TEST_EVIDENCE;
const password = process.env.STUDIO_TEST_PASSWORD;
assert.ok(url && password && environmentId, "started by the backend test only");
assert.ok(["127.0.0.1", "localhost"].includes(new URL(url).hostname), "only a loopback application");

const browser = await chromium.launch({ channel: process.env.STUDIO_BROWSER_CHANNEL || "msedge" });
const problems = [];
const SIZES = { desktop: { width: 1360, height: 900 }, tablet: { width: 820, height: 1100 }, phone: { width: 390, height: 844 } };

async function person(email) {
  const context = await browser.newContext({ viewport: SIZES.desktop, acceptDownloads: true });
  const page = await context.newPage();
  page.setDefaultTimeout(30000);
  page.on("pageerror", (e) => { console.log("PAGEERROR", email, e.message.slice(0, 300)); problems.push(`${email}: ${e.message}`); });
  page.on("response", (r) => { if (r.status() === 404) console.log("404", email, new URL(r.url()).pathname); });
  page.on("response", (r) => {
    if (r.status() >= 500) problems.push(`${email}: ${r.status()} ${new URL(r.url()).pathname}`);
  });
  await page.goto(url);
  await page.getByRole("textbox", { name: "Email" }).fill(email);
  await page.getByRole("textbox", { name: "Password" }).fill(password);
  await page.getByRole("button", { name: "Sign In", exact: true }).click();
  await page.getByRole("button", { name: "Functional Testing" }).first().waitFor();
  return page;
}
const openWorkspace = async (page) => {
  await page.getByRole("button", { name: "Functional Testing" }).first().click();
};
// Nothing scrolls sideways and no control or table sticks out of its place.
const fits = async (page, name) => {
  for (const [size, viewport] of Object.entries(SIZES)) {
    await page.setViewportSize(viewport);
    await page.waitForTimeout(250);
    // However narrow the screen, the person can see which page they are on.
    await expect(page.getByRole("navigation", { name: "Breadcrumb" }).getByText("Functional Testing")).toBeVisible();
    for (const theme of ["light", "dark"]) {
      const dark = (await page.evaluate(() => document.documentElement.classList.contains("dark")));
      if ((theme === "dark") !== dark) {
        await page.getByRole("button", { name: /Switch to (dark|light) theme/ }).first().click();
        await page.waitForTimeout(200);
      }
      const over = await page.evaluate(() => {
        // Something inside a strip or table that scrolls sideways by design is reachable; anything else that sticks out is not.
        const scrolls = (el) => {
          for (let up = el.parentElement; up && up.tagName !== "MAIN"; up = up.parentElement)
            if (["auto", "scroll"].includes(getComputedStyle(up).overflowX)) return true;
          return false;
        };
        const wide = [...document.querySelectorAll("main *")].filter((el) => {
          const box = el.getBoundingClientRect();
          return box.width > 0 && box.right > document.documentElement.clientWidth + 1 && getComputedStyle(el).position !== "fixed"
            && !scrolls(el);
        }).slice(0, 3).map((el) => el.tagName + "." + el.className + " " + (el.textContent || "").slice(0, 40));
        return { page: document.documentElement.scrollWidth - document.documentElement.clientWidth, wide };
      });
      assert.ok(over.page <= 1, `${name} scrolls sideways by ${over.page}px at ${size} (${theme}): ${over.wide.join(" | ")}`);
      assert.deepEqual(over.wide, [], `${name} has content outside the screen at ${size} (${theme})`);
      if (shots) {
        // The window is made as tall as the page, so that one plain picture shows all of it.
        const height = await page.evaluate(() => document.documentElement.scrollHeight);
        await page.setViewportSize({ width: viewport.width, height: Math.min(Math.max(height, viewport.height), 7000) });
        await page.waitForTimeout(150);
        await page.screenshot({ path: path.join(shots, `${name}-${size}-${theme}.png`), animations: "disabled" });
        await page.setViewportSize(viewport);
      }
    }
  }
  await page.setViewportSize(SIZES.desktop);
  if (await page.evaluate(() => document.documentElement.classList.contains("dark")))
    await page.getByRole("button", { name: "Switch to light theme" }).first().click();
};

try {
  const ba = await person("ba@example.test");
  const su = await person("su@example.test");

  // 1. The Business Analyst has no access yet and can ask for it.
  await openWorkspace(ba);
  await expect(ba.getByText("You do not have access to run functional tests yet")).toBeVisible();
  await ba.getByLabel("Why you need it (optional)").fill("Checking the register screens before release.");
  await ba.getByRole("button", { name: "Request access" }).click();
  await expect(ba.getByRole("status").filter({ hasText: "Please wait for approval" }).first()).toBeVisible();
  await fits(ba, "01-ba-requested");

  // 2. The Super User sees the request and approves it.
  await openWorkspace(su);
  const list = su.locator("section.panel", { has: su.getByRole("heading", { name: /^Access requests/ }) });
  await expect(list).toContainText("Checking the register screens before release.");
  await fits(su, "02-su-access-requests");
  await list.getByRole("button", { name: "Approve" }).click();
  await expect(list.getByText("approved", { exact: false }).first()).toBeVisible();

  // 3. Without signing in again, the Business Analyst's workspace unlocks and shows the authorized application.
  await expect(ba.getByRole("region", { name: "Functional testing", exact: true })).toBeVisible({ timeout: 60000 });
  await expect(ba.getByLabel("Application", { exact: true })).toBeVisible({ timeout: 60000 });
  await expect(ba.getByText("You do not have access to run functional tests yet")).toHaveCount(0);
  // A person who was granted access is not the Super User, and the button on the application they may test must work.
  await expect(ba.getByRole("button", { name: "Run Functional Testing" })).toBeEnabled();
  await expect(ba.getByText("Autonomous AI Testing is not available")).toHaveCount(0);
  await fits(ba, "03-ba-unlocked");

  // 4. The Super User imports a smoke suite, approves exactly what was imported and runs it on the application.
  await su.getByLabel("Application", { exact: true }).selectOption(environmentId);
  const suite = [
    "Case ID,Title,Steps,Expected result,Priority",
    'TC-1,Open the customer list,"open /customers\nexpect text ""Customers""",The list is shown,High',
    'TC-2,Renamed button,"open /customers/new\nfill ""First name"" with ""Visual""\nfill ""Age"" with ""41""\nfill ""Email"" with ""visual@mail.example""\nclick ""Register customer now""\nexpect text ""Customer registered.""",A customer is registered,Medium',
    'TC-3,Missing text,"open /customers\nexpect text ""Quarterly revenue""",It is shown,High',
  ].join("\n");
  await su.getByLabel(/Spreadsheet of cases/).setInputFiles({ name: "smoke.csv", mimeType: "text/csv", buffer: Buffer.from(suite) });
  await expect(su.getByText(/3 cases · waiting for approval/)).toBeVisible();
  await expect(su.getByRole("button", { name: "Run Functional Testing" })).toHaveCount(1);
  await fits(su, "04-su-smoke-imported");
  await su.getByRole("button", { name: "Approve exactly these cases" }).click();
  await su.getByRole("button", { name: "Run smoke suite" }).click();
  const alerts = await su.getByRole("alert").allTextContents();
  assert.deepEqual(alerts, [], "alerts after starting the smoke suite: " + alerts.join(" | "));
  await expect(su.getByText(/smoke suite is running/)).toBeVisible();
  const finished = async () => su.evaluate(async () => {
    const rows = (await (await fetch("/api/functional-tests/sessions")).json()).sessions ?? [];
    return rows.length > 0 && !["queued", "running", "starting", "stopping"].includes(rows[0].status) ? rows[0].status : "";
  });
  await expect.poll(finished, { timeout: 240000, intervals: [2000] }).not.toBe("");
  await su.reload();
  await openWorkspace(su);
  // After a reload the application is chosen again; the list of applications must still load.
  await su.getByLabel("Application", { exact: true }).selectOption(environmentId);
  const results = su.getByRole("region", { name: "Smoke suite results" });
  await expect(results).toContainText("2 passed", { timeout: 60000 });
  await expect(results).toContainText("1 failed");
  await expect(results).toContainText("Quarterly revenue");
  await expect(results).toContainText("no model was used");
  await expect(results).toContainText("used “Register customer”");
  await expect(su.getByRole("button", { name: "Run Functional Testing" })).toHaveCount(1);
  await fits(su, "05-su-smoke-results");
  assert.deepEqual(problems, [], problems.join("\n"));
  console.log("ok");
} finally {
  await browser.close();
}
