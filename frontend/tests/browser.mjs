// Driven by pytest against a disposable MongoDB database and a synthetic HTTP provider.
// Signs in with a synthetic account the test seeds, then exercises all six source kinds.
import assert from "node:assert/strict";
import path from "node:path";
import { chromium } from "@playwright/test";

const [url, fixtureDir] = process.argv.slice(2);
const email = process.env.STUDIO_TEST_EMAIL;
const password = process.env.STUDIO_TEST_PASSWORD;
assert.ok(email && password, "The test harness supplies a synthetic account.");
const browser = await chromium.launch({
  channel: process.env.STUDIO_BROWSER_CHANNEL || "msedge",
  args: [
    "--use-fake-ui-for-media-stream",
    "--use-fake-device-for-media-stream",
    "--use-file-for-fake-audio-capture=" + path.join(fixtureDir, "library.wav"),
  ],
});
let page;
try {
  const context = await browser.newContext({
    permissions: ["microphone"],
    viewport: { width: 1366, height: 768 },
  });
  page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const nav = page.getByRole("complementary", { name: "Main navigation" });
  const go = (name) => nav.getByRole("button", { name, exact: true }).click();

  // Protected API routes reject requests without a session.
  assert.equal((await context.request.get(url + "/api/catalog/projects")).status(), 401);

  // Sign in. A wrong password is rejected first.
  await page.goto(url);
  await page.getByRole("heading", { name: "Welcome back" }).waitFor();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill("not-the-password");
  await page.getByRole("button", { name: "Sign In" }).click();
  await page.getByText("Incorrect email or password.").waitFor();
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign In" }).click();
  await page.getByRole("heading", { name: "Control Center", level: 1 }).waitFor();

  // Theme persists across reloads, and the session survives a reload.
  await page.getByRole("button", { name: "Switch to dark theme" }).click();
  await page.reload();
  await page.getByRole("button", { name: "Switch to light theme" }).click();

  // Testing a provider connection does not save it.
  await go("Settings");
  await page.getByRole("heading", { name: "AI Settings", level: 1 }).waitFor();
  await page.getByRole("button", { name: "Test Connection" }).click();
  await page.getByText(/^Connected to /).waitFor();

  // Create the project context from AI-Assisted Setup.
  await go("Generate Requirements");
  await page.getByRole("heading", { name: "AI-Assisted Setup", level: 1 }).waitFor();
  for (const [kind, name] of [
    ["project", "Browser project"],
    ["feature", "Lending"],
    ["release", "v1"],
  ]) {
    await page.getByRole("button", { name: "New " + kind, exact: true }).click();
    const drawer = page.getByRole("dialog");
    await drawer.getByLabel("Name").fill(name);
    await drawer.getByRole("button", { name: "Save" }).click();
    await drawer.waitFor({ state: "detached" });
  }
  const files = page.locator("input[type=file]");
  for (const file of ["library.docx", "library.xlsx", "library.wav", "library.mp4"])
    await files.setInputFiles(path.join(fixtureDir, file));
  const queue = page.getByRole("list", { name: "Uploaded sources" });
  for (const kind of ["Word", "Excel", "Audio", "Video"])
    await queue.getByText(new RegExp("^" + kind + " · ")).waitFor();
  await page.getByLabel("Text context").fill("Members must renew books online.");

  // Real MediaRecorder capture from the synthetic microphone; navigation does not stop it.
  await page.getByRole("tab", { name: "Start talking" }).click();
  await page.getByRole("button", { name: "Start talking" }).click();
  await page.getByText(/Recording · 0:02/).waitFor();
  await go("Projects");
  await go("Generate Requirements");
  await page.getByText(/Recording · 0:06/).waitFor();
  await page.getByRole("button", { name: "Stop recording" }).click();
  await queue.locator("audio[controls]").waitFor();
  await queue.getByText(/^Voice · /).waitFor();

  await page.locator(".actionbar").getByRole("button", { name: "Generate Requirements" }).click();
  await page.getByText("Processing analysis").waitFor();
  const reviewButton = page
    .locator(".run-panel")
    .getByRole("button", { name: "Review requirements", exact: true });
  await reviewButton.waitFor({ timeout: 180000 });
  if (process.env.STUDIO_DEBUG) console.log(await page.locator(".run-panel").innerText());
  await reviewButton.click();

  // Review: reject, rewrite with an AI proposal, then approve.
  const detail = page.locator(".detail").first();
  await detail.getByRole("heading", { name: "Renew borrowed books", exact: true }).waitFor();
  await detail.getByRole("button", { name: "Reject", exact: true }).click();
  await detail.locator(".st", { hasText: "Rejected" }).waitFor();
  await detail.getByRole("button", { name: "Rewrite", exact: true }).click();
  const drawer = page.getByRole("dialog", { name: "Rewrite requirement" });
  await drawer.getByLabel("AI rewrite instructions").fill("Clarify active loans.");
  await drawer.getByRole("button", { name: "Propose rewrite" }).click();
  await page.waitForFunction(() => document.querySelector("#rw-title")?.value === "Online loan renewal");
  await drawer.getByLabel("Title").fill("Library loan renewal");
  await drawer.getByRole("button", { name: "Save Revision" }).click();
  await detail.getByRole("heading", { name: "Library loan renewal" }).waitFor();
  await detail.getByRole("button", { name: "Approve", exact: true }).click();
  await detail.locator(".st", { hasText: "Approved" }).waitFor();
  assert.equal(await detail.getByRole("button", { name: "Rewrite" }).count(), 0);

  // Approved requirements are a read-only table with one row per requirement.
  await page.reload();
  await go("Approved Requirements");
  await page.getByLabel("Search requirements").fill("Library");
  await page.getByLabel("Category filter").selectOption("Functional");
  const rows = page.locator(".tbl tbody tr");
  await rows.first().waitFor();
  assert.equal(await rows.count(), 1);
  await rows.first().getByRole("button", { name: "Library loan renewal" }).click();
  const view = page.getByRole("dialog").first();
  assert.equal(await view.getByRole("button", { name: "Approve" }).count(), 0);
  await view.getByRole("button", { name: "History", exact: true }).click();
  await page.getByText(/v2 · approved/).first().waitFor();
  await page.keyboard.press("Escape");
  await page.keyboard.press("Escape");

  // History lists the analysis with real usage.
  await go("Analysis History");
  await page.getByRole("table", { name: "Analysis history" }).getByText("Completed").waitFor();

  // No horizontal overflow at the supported widths.
  for (const [width, height] of [
    [1440, 900],
    [1024, 768],
    [390, 844],
  ]) {
    await page.setViewportSize({ width, height });
    if (width < 860) {
      await page.getByRole("button", { name: "Open navigation" }).click();
    }
    await go("Generate Requirements");
    assert.equal(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      true,
      "horizontal overflow at " + width + "px",
    );
  }

  // Sign out invalidates the session.
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.getByRole("button", { name: "Profile menu" }).click();
  await page.getByRole("menuitem", { name: "Sign out" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Sign out" }).click();
  await page.getByRole("heading", { name: "Welcome back" }).waitFor();
  assert.equal((await context.request.get(url + "/api/catalog/projects")).status(), 401);
  assert.deepEqual(errors, []);
} catch (error) {
  if (page && process.env.STUDIO_FAILURE_SHOT)
    await page.screenshot({ path: process.env.STUDIO_FAILURE_SHOT, fullPage: true }).catch(() => {});
  throw error;
} finally {
  await browser.close();
}
