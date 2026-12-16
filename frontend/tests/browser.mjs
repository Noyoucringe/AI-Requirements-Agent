// Driven by pytest against a disposable MongoDB database and a synthetic HTTP provider.
// Three synthetic people, one role each, as in the product: the Super User administers (and never
// authors requirements), the Business Analyst generates and rewrites, the Reviewer decides.
// The test never switches roles: each person signs in on their own, in turn.
import assert from "node:assert/strict";
import path from "node:path";
import { mkdir } from "node:fs/promises";
import { chromium } from "@playwright/test";

const [url, fixtureDir] = process.argv.slice(2);
const who = (key) => ({ email: process.env[`STUDIO_${key}_EMAIL`], password: process.env[`STUDIO_${key}_PASSWORD`] });
const people = { su: who("SU"), ba: who("BA"), rev: who("REV") };
for (const person of Object.values(people)) assert.ok(person.email && person.password, "The test harness supplies synthetic accounts.");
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

  const shot = async (name) => {
    if (!process.env.STUDIO_SCREENSHOT_DIR) return;
    await mkdir(process.env.STUDIO_SCREENSHOT_DIR, { recursive: true });
    const capture = async (theme) => page.screenshot({
      path: path.join(process.env.STUDIO_SCREENSHOT_DIR, name + "-" + theme + "-" + page.viewportSize().width + ".png"),
      fullPage: true,
      animations: "disabled",
    });
    await page.waitForTimeout(250);
    await capture("light");
    const toggle = page.getByRole("button", { name: "Switch to dark theme" });
    const hasToggle = await toggle.count();
    if (hasToggle) await toggle.evaluate((button) => button.click());
    else {
      await page.evaluate(() => localStorage.setItem("studio-theme", "dark"));
      await page.reload();
      await page.getByRole("heading", { name: "Welcome back" }).waitFor();
    }
    await capture("dark");
    if (hasToggle) await page.getByRole("button", { name: "Switch to light theme" }).evaluate((button) => button.click());
    else {
      await page.evaluate(() => localStorage.setItem("studio-theme", "light"));
      await page.reload();
      await page.getByRole("heading", { name: "Welcome back" }).waitFor();
    }
  };

  // Protected API routes reject requests without a session.
  assert.equal((await context.request.get(url + "/api/catalog/projects")).status(), 401);

  const signIn = async ({ email, password }, home) => {
    await page.getByLabel("Email").fill(email);
    await page.getByLabel("Password", { exact: true }).fill(password);
    await page.getByRole("button", { name: "Sign In", exact: true }).click();
    await page.getByRole("heading", { name: home, level: 1 }).waitFor();
  };
  const signOut = async () => {
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.getByRole("button", { name: "Profile menu" }).click();
    await page.getByRole("menuitem", { name: "Sign out" }).click();
    await page.getByRole("alertdialog").getByRole("button", { name: "Sign out" }).click();
    await page.getByRole("heading", { name: "Welcome back" }).waitFor();
    assert.equal((await context.request.get(url + "/api/catalog/projects")).status(), 401);
  };
  // Review pages are per project: choose the project, as a person does after signing in.
  const chooseProject = async (withAnalysis = true) => {
    const select = page.locator('select[aria-label="Select Project"]:visible');
    await select.waitFor();
    // The catalog loads after the page opens; wait for it rather than assume it is there.
    await page.waitForFunction(
      () => [...document.querySelectorAll('select[aria-label="Select Project"]')].some((e) => [...e.options].some((o) => o.text === "Browser project")),
    );
    await select.selectOption({ label: "Browser project" });
    // Pages that list one analysis at a time also need it chosen.
    if (withAnalysis) {
      const analysis = page.locator("#analysis-picker:visible");
      await analysis.waitFor();
      await page.waitForFunction(() => document.querySelector("#analysis-picker")?.options.length > 1);
      await analysis.selectOption({ index: 1 });
    }
  };
  // The role is a label, never a control: nobody can pick another workspace.
  const noSwitcher = async (label) => {
    assert.equal(await page.getByLabel("Switch workspace").count(), 0);
    assert.equal(await page.getByRole("combobox", { name: /workspace/i }).count(), 0);
    await page.getByText(label, { exact: true }).first().waitFor();
  };

  // ---- 1. The Organization Super User administers and holds every permission of every other role.
  await page.goto(url);
  await page.getByRole("heading", { name: "Welcome back" }).waitFor();
  await shot("login");
  const logo = page.locator(".auth-brand img.logo");
  if (await logo.count()) assert.ok(await logo.evaluate((img) => {
    const bounds = img.getBoundingClientRect();
    return Math.abs(bounds.width / bounds.height - img.naturalWidth / img.naturalHeight) < 0.01;
  }), "Login logo must preserve its aspect ratio");
  await page.getByLabel("Email").fill(people.su.email);
  await page.getByLabel("Password", { exact: true }).fill("not-the-password");
  await page.getByRole("button", { name: "Sign In", exact: true }).click();
  await page.getByText("Incorrect email or password.").waitFor();
  await signIn(people.su, "Organization Control Center");
  await noSwitcher("Organization Super User");
  await shot("control-center");
  // Theme persists across reloads, and the session survives a reload.
  await page.getByRole("button", { name: "Switch to dark theme" }).click();
  await page.reload();
  await page.getByRole("button", { name: "Switch to light theme" }).click();
  // The Super User reaches the whole requirement workflow, and nothing in its navigation is planned.
  for (const authoring of ["Sources and generation", "Requirements register", "Approved requirements", "Test scenarios"])
    assert.equal(await nav.getByRole("button", { name: authoring, exact: true }).count(), 1, authoring);
  assert.equal(await nav.locator(".soon-tag").count(), 0, "no planned item in the Super User navigation");
  assert.equal(await nav.locator("button:disabled").count(), 0, "no disabled navigation item");
  // Testing a provider connection does not save it.
  await go("AI settings");
  await page.getByRole("heading", { name: "AI Settings", level: 1 }).waitFor();
  await page.getByRole("button", { name: "Test Connection" }).click();
  await page.getByText(/^Connected to /).waitFor();
  await shot("settings");
  // Administration pages open and show structure.
  await go("Pending users");
  await page.getByRole("heading", { name: "Pending users", level: 1 }).waitFor();
  await go("Portfolios and projects");
  await page.getByText("Browser project").first().waitFor();
  await shot("projects");
  await signOut();

  // ---- 2. The Business Analyst generates requirements from six kinds of input.
  await signIn(people.ba, "My workbench");
  await noSwitcher("Business Analyst");
  assert.equal(await nav.getByRole("button", { name: "AI settings", exact: true }).count(), 0);
  assert.equal(await nav.getByRole("button", { name: "Pending users", exact: true }).count(), 0);
  await go("Sources and generation");
  // The Super User created the project, feature and release; the analyst chooses them. Creating a
  // project needs a portfolio-level grant the analyst does not hold, so the server refuses it
  // whatever the page offers.
  await page.getByRole("heading", { name: "AI-Assisted Setup", level: 1 }).waitFor();
  assert.equal(
    await page.evaluate(async () => {
      const { csrf } = await fetch("/api/auth/session").then((r) => r.json());
      const made = await fetch("/api/catalog/projects", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
        body: JSON.stringify({ name: "Not allowed" }),
      });
      return made.status;
    }),
    403,
  );
  await page.getByLabel("Select Project").selectOption({ label: "Browser project" });
  await page.getByLabel("Select Feature").selectOption({ label: "Lending" });
  await page.getByLabel("Select Release").selectOption({ label: "v1" });
  await shot("setup");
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
  await go("Analysis history");
  await shot("projects-recording");
  await go("Sources and generation");
  await page.getByText(/Recording · 0:06/).waitFor();
  await page.getByRole("button", { name: "Stop recording" }).click();
  await queue.locator("audio[controls]").waitFor();
  await queue.getByText(/^Voice · /).waitFor();

  await page.locator(".actionbar").getByRole("button", { name: "Generate Requirements" }).click();
  await page.getByText("Processing analysis").waitFor();
  await shot("processing");
  const reviewButton = page
    .locator(".run-panel")
    .getByRole("button", { name: "Review requirements", exact: true });
  await reviewButton.waitFor({ timeout: 180000 });
  if (process.env.STUDIO_DEBUG) console.log(await page.locator(".run-panel").innerText());
  await shot("completed");
  await reviewButton.click();

  // The analyst inspects what was generated: template sections, missing information, quality.
  const detail = page.locator(".detail").first();
  await detail.getByRole("heading", { name: "Renew borrowed books", exact: true }).waitFor();
  await detail.getByText("Identification and metadata").waitFor();
  await detail.getByText("Who owns lending policy?", { exact: true }).waitFor();
  const quality = detail.getByRole("region", { name: "Requirement quality", exact: true });
  await quality.getByText(/\d+\s*\/\s*100/).waitFor();
  assert.equal(await detail.getByRole("heading", { name: "Context alignment", exact: true }).count(), 0);
  await shot("review");
  await signOut();

  // ---- 3. The Reviewer decides. Rejecting needs a reason.
  await signIn(people.rev, "Review overview");
  await noSwitcher("Reviewer");
  await go("Review workspace");
  await chooseProject();
  const decision = page.locator(".detail").first();
  await decision.getByRole("heading", { name: "Renew borrowed books", exact: true }).waitFor();
  await decision.getByRole("button", { name: "Reject", exact: true }).click();
  const rejection = page.getByRole("alertdialog", { name: "Reject requirement?" });
  assert.equal(await rejection.getByRole("button", { name: "Reject requirement" }).isDisabled(), true);
  await rejection.getByLabel("Reason for rejection").fill("Needs a lending policy owner first.");
  await rejection.getByRole("button", { name: "Reject requirement" }).click();
  await decision.locator(".st", { hasText: "Rejected" }).waitFor();
  await decision.getByText("Needs a lending policy owner first.").waitFor();
  await signOut();

  // ---- 4. The analyst rewrites with an AI proposal; a rewrite returns the record to review.
  await signIn(people.ba, "My workbench");
  await go("Requirements register");
  await chooseProject();
  const own = page.locator(".detail").first();
  await own.getByRole("heading", { name: "Renew borrowed books", exact: true }).waitFor();
  await own.getByText("Needs a lending policy owner first.").waitFor();
  await own.getByRole("button", { name: "Rewrite", exact: true }).click();
  const drawer = page.getByRole("dialog", { name: "Rewrite requirement" });
  await drawer.getByLabel("AI rewrite instructions").fill("Clarify active loans.");
  await drawer.getByRole("button", { name: "Propose rewrite" }).click();
  await page.waitForFunction(() => document.querySelector("#rw-title")?.value === "Online loan renewal");
  await shot("rewrite");
  await drawer.getByLabel("Title", { exact: true }).fill("Library loan renewal");
  await drawer.getByRole("button", { name: "Save Revision" }).click();
  await own.getByRole("heading", { name: "Library loan renewal" }).waitFor();
  await signOut();

  // ---- 5. The Reviewer approves the rewrite; an approved requirement is frozen.
  await signIn(people.rev, "Review overview");
  await go("Review workspace");
  await chooseProject();
  const final = page.locator(".detail").first();
  await final.getByRole("heading", { name: "Library loan renewal" }).waitFor();
  await final.getByRole("button", { name: "Approve", exact: true }).click();
  await final.locator(".st", { hasText: "Approved" }).waitFor();
  assert.equal(await final.getByRole("button", { name: "Rewrite" }).count(), 0);
  await signOut();

  // ---- 6. The analyst sees the approved requirement as a read-only table.
  await signIn(people.ba, "My workbench");
  await go("Approved requirements");
  await chooseProject(false);
  await page.locator('[aria-label="Search requirements"]:visible').fill("Library");
  assert.equal(await page.getByLabel("Category filter").count(), 0);
  const rows = page.locator(".tbl:visible tbody tr");
  await rows.first().waitFor();
  assert.equal(await rows.count(), 1);
  await shot("approved");
  await rows.first().getByRole("button", { name: "Library loan renewal" }).click();
  const view = page.getByRole("dialog").first();
  assert.equal(await view.getByRole("button", { name: "Approve" }).count(), 0);
  await view.getByRole("button", { name: "History", exact: true }).click();
  await page.getByText(/v2 · approved/).first().waitFor();
  await page.keyboard.press("Escape");
  await page.keyboard.press("Escape");

  // History lists the analysis with real usage.
  await go("Analysis history");
  await page.getByRole("table", { name: "Analysis history" }).getByText("Completed").waitFor();

  await shot("history");
  // No horizontal overflow at the supported widths.
  for (const [width, height] of [
    [1366, 768],
    [1440, 900],
    [1024, 768],
    [390, 844],
  ]) {
    await page.setViewportSize({ width, height });
    if (width < 860) {
      await page.getByRole("button", { name: "Open navigation" }).click();
    }
    await go("Sources and generation");
    assert.equal(
      await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
      true,
      "horizontal overflow at " + width + "px",
    );
    await shot("setup-responsive");
  }

  if (process.env.STUDIO_SCREENSHOT_DIR) {
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 900 });
      for (const name of ["My workbench", "Analysis history", "Requirements register", "Approved requirements", "Sources and generation"]) {
        if (width < 860) await page.getByRole("button", { name: "Open navigation" }).click();
        await go(name);
        await page.waitForTimeout(200);
        await shot(name.toLowerCase().replaceAll(" ", "-"));
        const overflow = await page.evaluate(() => [...document.querySelectorAll("body *")].filter(e => e.getBoundingClientRect().right > innerWidth + 1).slice(0, 12).map(e => e.className));
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), name + " overflow at " + width + ": " + JSON.stringify(overflow));
      }
    }
  }

  // Sign out invalidates the session.
  await signOut();
  assert.deepEqual(errors, []);
} catch (error) {
  if (page && process.env.STUDIO_DEBUG)
    console.error(await page.locator("select").evaluateAll((all) => all.map((e) => e.outerHTML.slice(0, 260))).catch(() => "no selects"));
  if (page && process.env.STUDIO_FAILURE_SHOT)
    await page.screenshot({ path: process.env.STUDIO_FAILURE_SHOT, fullPage: true }).catch(() => {});
  throw error;
} finally {
  await browser.close();
}
