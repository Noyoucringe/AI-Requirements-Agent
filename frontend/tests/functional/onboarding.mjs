// Multi-user onboarding, driven through separate browser contexts (separate cookie jars) against a
// throwaway application: real API, real MongoDB test database, stubbed Google token check. A Google
// popup cannot be automated, so identities are submitted to the real federated endpoint with a
// synthetic token that only that stub accepts.
//
// Started by backend.functional_testing with the application URL as its argument. Every step is
// reported as one JSON line; evidence is written to STUDIO_TEST_EVIDENCE. Traces go to its raw/
// folder as recorded, so the runner can remove credentials before keeping them. A "stop" line on
// standard input saves what can be saved and ends the script.
import assert from "node:assert/strict";
import path from "node:path";
import { chromium, expect as baseExpect } from "@playwright/test";

// Anything read from the screen is asserted with a retrying expectation: a list or summary that is
// still loading is not a failure, one that never becomes right is.
const expect = baseExpect.configure({ timeout: 15000 });

const url = process.argv[2];
const evidence = process.env.STUDIO_TEST_EVIDENCE;
const password = process.env.STUDIO_TEST_PASSWORD;
assert.ok(url && evidence && password, "started by backend.functional_testing only");
assert.ok(["127.0.0.1", "localhost"].includes(new URL(url).hostname), "only a loopback application");

const emit = (event) => process.stdout.write(JSON.stringify(event) + "\n");
const pages = new Map(); // actor -> page
const contexts = new Map(); // actor -> browser context, one trace each
const pageErrors = [];
const serverErrors = [];
let sequence = 0;
let current = null;
let inProgress = null; // when the step now running started
let stopping = false;
const forever = () => new Promise(() => {}); // the stop handler ends the process

const note = (text) => current.observations.push(text);
const shot = async (actor, name) => {
  const file = `${String(sequence).padStart(2, "0")}-${name}.png`;
  await pages.get(actor).screenshot({ path: path.join(evidence, file), fullPage: true, animations: "disabled" });
  current.screenshots.push(file);
};

async function step(step_id, title, actor, body) {
  if (stopping) await forever();
  current = { event: "step", seq: ++sequence, step_id, title, actor, observations: [], screenshots: [] };
  emit({ ...current, event: "step_started" });
  const started = (inProgress = Date.now());
  try {
    await body(pages.get(actor));
    if (stopping) await forever();
    emit({ ...current, status: "passed", duration_ms: Date.now() - started });
    inProgress = null;
  } catch (error) {
    if (stopping) await forever(); // interrupted, not failed
    // Keep what every participant was looking at when it went wrong.
    for (const who of pages.keys()) await shot(who, `failure-${step_id}-${who}`).catch(() => undefined);
    emit({ ...current, status: "failed", duration_ms: Date.now() - started, error: String(error.message || error).slice(0, 1500) });
    inProgress = null;
    throw error;
  }
}

const browser = await chromium.launch({ channel: process.env.STUDIO_BROWSER_CHANNEL || "msedge" });

async function saveTraces() {
  for (const [actor, context] of contexts) {
    contexts.delete(actor);
    await context.tracing
      .stop({ path: path.join(evidence, "raw", `trace-${actor}.zip`) })
      .catch((error) => process.stderr.write(`trace for ${actor} not saved: ${error.message}\n`));
  }
}

process.stdin.setEncoding("utf8");
process.stdin.on("data", async (text) => {
  if (stopping || !text.includes("stop")) return;
  stopping = true;
  if (inProgress) {
    for (const who of pages.keys()) await shot(who, `stopped-${current.step_id}-${who}`).catch(() => undefined);
    emit({ ...current, status: "stopped", duration_ms: Date.now() - inProgress });
  }
  await saveTraces();
  await browser.close().catch(() => undefined);
  process.exit(3);
});

async function join(actor, viewport = { width: 1440, height: 900 }) {
  const context = await browser.newContext({ viewport });
  await context.tracing.start({ screenshots: true, snapshots: true, sources: false, title: actor });
  contexts.set(actor, context);
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  page.on("console", (m) => { if (m.type() === "error") process.stderr.write(`${actor} console: ${m.text()}\n`); });
  page.on("pageerror", (e) => pageErrors.push(`${actor}: ${e.message}`));
  page.on("response", (r) => { if (r.status() >= 500) serverErrors.push(`${actor}: ${r.status()} ${new URL(r.url()).pathname}`); });
  pages.set(actor, page);
  return page;
}

// Sign-in, sign-out and probes made from inside a page use that page's own cookies.
const federated = (page, email, name) =>
  page.evaluate(async (token) => {
    const r = await fetch("/api/auth/federated", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id_token: token }),
    });
    return r.status;
  }, `synthetic:${email}:${name}`);

const access = (page) =>
  page.evaluate(async () => {
    const me = await fetch("/api/access/me").then((r) => r.json());
    const projects = await fetch("/api/catalog/projects").then((r) => r.json());
    return { workspaces: me.workspaces.map((w) => w.role_id), projects: projects.map((p) => p.name), state: me.access.state };
  });

let status = "failed";
try {
  const admin = await join("super_user");
  const guest = await join("colleague");

  await step("super_user_signs_in", "The Super User signs in", "super_user", async () => {
    await admin.goto(url);
    await admin.getByRole("textbox", { name: "Email" }).fill("su@example.test");
    await admin.getByRole("textbox", { name: "Password" }).fill(password);
    await admin.getByRole("button", { name: "Sign In", exact: true }).click();
    await admin.getByRole("heading", { name: "Organization Control Center" }).waitFor();
    assert.equal(await admin.getByLabel("Switch workspace").count(), 0);
    await admin.getByRole("button", { name: "Pending users: 0. Open" }).waitFor();
    note("Landed on the Organization Control Center with no workspace switcher; Pending users: 0.");
    await shot("super_user", "control-center");
  });

  await step("visitor_sees_sign_in", "A second person sees only the sign-in screen", "colleague", async () => {
    await guest.goto(url);
    await guest.getByRole("heading", { name: "Welcome back" }).waitFor();
    const refused = (await guest.request.get(url + "/api/catalog/projects")).status();
    assert.equal(refused, 401);
    note("Separate cookie jar: sign-in screen, and the project API answers 401.");
  });

  await step("colleague_registers", "The colleague registers and waits for a role", "colleague", async () => {
    assert.equal(await federated(guest, "colleague@example.test", "Colleague Example"), 200);
    await guest.reload();
    await guest.getByRole("heading", { name: "Awaiting role assignment" }).waitFor();
    for (const phrase of ["Please wait for the administrator to assign your role.", "Your account has been created successfully", "colleague@example.test", "Colleague Example"])
      await expect(guest.locator("body")).toContainText(phrase);
    await shot("colleague", "awaiting-role");
  });

  await step("pending_account_has_no_access", "The pending account can reach nothing", "colleague", async () => {
    assert.equal(await guest.getByRole("navigation").count(), 0);
    assert.equal(await guest.getByRole("combobox").count(), 0);
    const probe = await guest.evaluate(async () => {
      const csrf = (await fetch("/api/auth/session").then((r) => r.json())).csrf;
      const out = {};
      for (const [key, method, path, body] of [
        ["projects", "GET", "/api/catalog/projects"], ["settings", "GET", "/api/settings"], ["workspace", "GET", "/api/workspace"],
        ["pending", "GET", "/api/access/pending"], ["notifications", "GET", "/api/notifications"], ["audit", "GET", "/api/access/audit"],
        ["switch_role", "PUT", "/api/access/workspace", { role_id: "organization_super_user" }],
      ]) {
        const r = await fetch(path, { method, headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf }, body: body ? JSON.stringify(body) : undefined });
        out[key] = [r.status, r.status === 200 ? JSON.stringify(await r.json()).slice(0, 60) : ""];
      }
      return out;
    });
    assert.deepEqual(probe.projects, [200, "[]"]);
    for (const key of ["settings", "workspace", "pending", "notifications", "audit"]) assert.ok([401, 403, 404].includes(probe[key][0]), `${key} answered ${probe[key][0]}`);
    assert.ok([404, 405].includes(probe.switch_role[0]), `switch_role answered ${probe.switch_role[0]}`);
    note("Empty project list; other endpoints refused: " + JSON.stringify(Object.fromEntries(Object.entries(probe).map(([k, v]) => [k, v[0]]))));
    await guest.evaluate(() => { window.location.hash = "#/business_analyst/dash"; });
    await guest.waitForTimeout(500);
    assert.ok(await guest.getByRole("heading", { name: "Awaiting role assignment" }).isVisible());
    note("Typing a Business Analyst address still shows the waiting page.");
  });

  const bell = admin.getByRole("button", { name: /Notifications, 1 unread/ });
  const panel = admin.getByRole("dialog", { name: "Notifications" });

  await step("super_user_is_notified", "The Super User is notified without reloading", "super_user", async () => {
    await bell.waitFor();
    await admin.getByText("New user registered").first().waitFor();
    await admin.getByRole("button", { name: /Pending users: 1/ }).waitFor();
    note("Bell shows 1 unread, a toast appeared and the Pending users metric became 1.");
    await shot("super_user", "notified");
    await bell.click();
    await expect(panel).toContainText("Colleague Example");
    await shot("super_user", "notification-panel");
  });

  await step("super_user_assigns_role", "The Super User assigns Business Analyst on one project", "super_user", async () => {
    await panel.getByRole("button", { name: "Assign Role" }).click();
    const dialog = admin.getByRole("alertdialog", { name: "Assign role" });
    await dialog.waitFor();
    await expect(dialog.getByLabel("Role").locator("option")).toHaveText(["Organization User", "Portfolio Owner", "QCoE Leader / Client / Stakeholder", "Business Analyst", "Quality Engineer", "Reviewer", "Project Member"]);
    note("Seven assignable roles, Super User not among them.");
    await expect(dialog).toContainText("colleague@example.test");
    await dialog.getByLabel("Role").selectOption({ label: "Business Analyst" });
    await dialog.getByLabel(/Library Catalogue/).check();
    await expect(dialog.getByLabel("Assignment summary")).toContainText("Business Analyst on Library Catalogue");
    await shot("super_user", "assign-role");
    await dialog.getByRole("button", { name: "Assign Role & Activate" }).click();
    await dialog.waitFor({ state: "hidden" });
  });

  await step("colleague_enters_workspace", "The waiting browser opens the workspace by itself", "colleague", async () => {
    await guest.getByRole("complementary", { name: "Main navigation" }).waitFor();
    await expect(guest.getByText("Business Analyst", { exact: true }).first()).toBeVisible();
    await guest.getByText("Your access has been granted").waitFor();
    note("No reload or new sign-in: the Business Analyst workspace opened with a one-time message.");
    await shot("colleague", "business-analyst-workspace");
  });

  await step("colleague_scope_is_limited", "The colleague holds one role on one project", "colleague", async () => {
    assert.equal(await guest.getByLabel("Switch workspace").count(), 0);
    const mine = await access(guest);
    assert.deepEqual(mine, { workspaces: ["business_analyst"], projects: ["Library Catalogue"], state: "active" });
    note("One workspace (business_analyst) and one project; 'Member Loans' is not visible.");
  });

  await step("super_user_view_updates", "The Super User's view is brought up to date", "super_user", async () => {
    await admin.getByText("is now a Business Analyst").waitFor();
    await admin.getByRole("button", { name: "Refresh" }).click();
    await admin.getByText("Nobody is waiting").waitFor();
    await admin.getByRole("button", { name: "Notifications", exact: true }).waitFor();
    note("Confirmation shown, nobody waiting, and the unread badge is cleared.");
    await shot("super_user", "after-assignment");
  });

  await step("colleague_signs_in_again", "Signing in again goes straight to the workspace", "colleague", async () => {
    await guest.evaluate(async () => {
      const csrf = (await fetch("/api/auth/session").then((r) => r.json())).csrf;
      await fetch("/api/auth/logout", { method: "POST", headers: { "X-CSRF-Token": csrf } });
    });
    await guest.reload();
    await guest.getByRole("heading", { name: "Welcome back" }).waitFor();
    assert.equal(await federated(guest, "colleague@example.test", "Colleague Example"), 200);
    await guest.reload();
    await guest.getByRole("complementary", { name: "Main navigation" }).waitFor();
    assert.equal(await guest.getByRole("heading", { name: "Awaiting role assignment" }).count(), 0);
    note("No second role prompt.");
  });

  const third = await join("third_person", { width: 390, height: 800 });
  await step("waiting_page_on_small_screens", "The waiting page fits phone and tablet widths", "third_person", async () => {
    await third.goto(url);
    assert.equal(await federated(third, "third@example.test", "Third Person"), 200);
    await third.reload();
    await third.getByRole("heading", { name: "Awaiting role assignment" }).waitFor();
    const overflows = () => third.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    assert.equal(await overflows(), false);
    await shot("third_person", "waiting-390px");
    await third.setViewportSize({ width: 768, height: 1024 });
    assert.equal(await overflows(), false);
    await shot("third_person", "waiting-768px");
  });

  status = "passed";
} catch (error) {
  process.stderr.write(String(error.stack || error) + "\n");
  process.exitCode = 1;
} finally {
  if (stopping) await forever();
  await saveTraces();
  emit({ event: "result", status, page_errors: pageErrors, server_errors: serverErrors });
  await browser.close();
  process.stdin.destroy();
}
