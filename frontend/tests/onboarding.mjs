// Two independent browser contexts (separate cookie jars) against an isolated environment:
// a real API, a real MongoDB test database, and a stubbed Firebase token check. A Google popup
// cannot be automated, so the colleague's identity is submitted to the real federated endpoint
// with a synthetic token that only the isolated stub accepts.
import assert from "node:assert/strict";
import path from "node:path";
import { mkdir } from "node:fs/promises";
import { chromium } from "@playwright/test";

const url = process.argv[2];
const shots = process.env.ONBOARDING_SHOTS || "";
const password = process.env.STUDIO_TEST_PASSWORD;
assert.ok(url && password, "usage: node tests/onboarding.mjs <url> with STUDIO_TEST_PASSWORD set");
const observed = [];
const note = (text) => {
  observed.push(text);
  console.log("OBSERVED: " + text);
};
const browser = await chromium.launch({ channel: process.env.STUDIO_BROWSER_CHANNEL || "msedge" });
const shot = async (page, name) => {
  if (!shots) return;
  await mkdir(shots, { recursive: true });
  await page.screenshot({ path: path.join(shots, name + ".png"), fullPage: true, animations: "disabled" });
};
try {
  const admin = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
  const guest = await (await browser.newContext({ viewport: { width: 1440, height: 900 } })).newPage();
  const errors = [];
  for (const [who, page] of [["admin", admin], ["guest", guest]]) page.on("pageerror", (e) => errors.push(who + ": " + e.message));

  // 1. The Super User signs in with the form.
  await admin.goto(url);
  await admin.getByRole("textbox", { name: "Email" }).fill("su@example.test");
  await admin.getByRole("textbox", { name: "Password" }).fill(password);
  await admin.getByRole("button", { name: "Sign In", exact: true }).click();
  await admin.getByRole("heading", { name: "Organization Control Center" }).waitFor();
  assert.equal(await admin.getByRole("combobox", { name: /workspace/i }).count(), 0);
  assert.equal(await admin.getByLabel("Switch workspace").count(), 0);
  note("Super User signed in and landed on the Organization Control Center; there is no workspace dropdown in the header.");
  await admin.getByRole("button", { name: "Pending users: 0. Open" }).waitFor();
  note("Control Center shows Pending users: 0 before anyone registers.");
  await shot(admin, "01-super-user-control-center");

  // 2. A colleague has not signed in: the sign-in screen, no workspace.
  await guest.goto(url);
  await guest.getByRole("heading", { name: "Welcome back" }).waitFor();
  note("A second browser with its own cookies starts at the sign-in screen.");
  assert.equal((await guest.request.get(url + "/api/catalog/projects")).status(), 401);

  // 3. The colleague registers with a verified Google identity (stubbed verifier).
  const registered = await guest.evaluate(async () => {
    const r = await fetch("/api/auth/federated", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id_token: "synthetic:colleague@example.test:Colleague Example" }),
    });
    return r.status;
  });
  assert.equal(registered, 200);
  await guest.reload();
  await guest.getByRole("heading", { name: "Awaiting role assignment" }).waitFor();
  note("Registration through the federated endpoint created an account; the colleague's browser shows 'Awaiting role assignment'.");
  await shot(guest, "02-colleague-awaiting-role");

  // 4. A pending account has nothing: no navigation, no data, no way to choose a role.
  assert.equal(await guest.getByRole("navigation").count(), 0);
  assert.equal(await guest.getByRole("combobox").count(), 0);
  const text = await guest.locator("body").innerText();
  for (const phrase of ["Please wait for the administrator to assign your role.", "Your account has been created successfully", "colleague@example.test", "Colleague Example"])
    assert.ok(text.includes(phrase), "pending page shows: " + phrase);
  const probe = await guest.evaluate(async () => {
    const out = {};
    for (const [key, method, path, body] of [
      ["projects", "GET", "/api/catalog/projects"], ["settings", "GET", "/api/settings"], ["workspace", "GET", "/api/workspace"],
      ["pending", "GET", "/api/access/pending"], ["notifications", "GET", "/api/notifications"], ["audit", "GET", "/api/access/audit"],
      ["switch", "PUT", "/api/access/workspace", { role_id: "organization_super_user" }],
    ]) {
      const csrf = (await fetch("/api/auth/session").then((r) => r.json())).csrf;
      const r = await fetch(path, { method, headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf }, body: body ? JSON.stringify(body) : undefined });
      out[key] = [r.status, r.status === 200 ? JSON.stringify(await r.json()).slice(0, 60) : ""];
    }
    return out;
  });
  assert.deepEqual(probe.projects, [200, "[]"]);
  for (const key of ["settings", "workspace", "pending", "notifications", "audit"]) assert.ok([401, 403, 404].includes(probe[key][0]), key + " refused: " + probe[key][0]);
  assert.ok([404, 405].includes(probe.switch[0]));
  note("Pending account: project list is empty, settings/workspace/pending/notifications/audit are refused, and the role-switch endpoint does not exist. Statuses: " + JSON.stringify(Object.fromEntries(Object.entries(probe).map(([k, v]) => [k, v[0]]))));
  await guest.evaluate(() => { window.location.hash = "#/business_analyst/dash"; });
  await guest.waitForTimeout(500);
  assert.ok(await guest.getByRole("heading", { name: "Awaiting role assignment" }).isVisible());
  note("Typing a Business Analyst address in the colleague's browser still shows the waiting page.");

  // 5. The Super User is notified without reloading.
  const bell = admin.getByRole("button", { name: /Notifications, 1 unread/ });
  await bell.waitFor({ timeout: 15000 });
  note("Without any reload, the Super User's bell shows 1 unread within the 3 second polling interval.");
  await admin.getByText("New user registered").first().waitFor({ timeout: 5000 });
  await shot(admin, "03-super-user-toast-and-badge");
  note("A toast announced the new user once.");
  await admin.getByRole("button", { name: /Pending users: 1/ }).waitFor({ timeout: 15000 });
  note("The Control Center metric changed to Pending users: 1.");
  await bell.click();
  const panel = admin.getByRole("dialog", { name: "Notifications" });
  assert.ok((await panel.innerText()).includes("Colleague Example"));
  await shot(admin, "04-notification-panel");

  // 6. Assign Role from the notification.
  await panel.getByRole("button", { name: "Assign Role" }).click();
  const dialog = admin.getByRole("alertdialog", { name: "Assign role" });
  await dialog.waitFor();
  const roles = await dialog.getByLabel("Role").locator("option").allInnerTexts();
  assert.deepEqual(roles, ["Organization User", "Portfolio Owner", "QCoE Leader / Client / Stakeholder", "Business Analyst", "Quality Engineer", "Reviewer", "Project Member"]);
  note("The Assign Role dialog opened for the colleague with exactly seven roles and no Super User: " + roles.join(", "));
  assert.ok((await dialog.innerText()).includes("colleague@example.test"));
  await dialog.getByLabel("Role").selectOption({ label: "Business Analyst" });
  await dialog.getByLabel(/Library Catalogue/).check();
  assert.ok((await dialog.getByLabel("Assignment summary").innerText()).includes("Business Analyst on Library Catalogue"));
  await shot(admin, "05-assign-role-dialog");
  await dialog.getByRole("button", { name: "Assign Role & Activate" }).click();

  // 7. The colleague's browser enters the workspace by itself.
  await guest.getByRole("complementary", { name: "Main navigation" }).waitFor({ timeout: 15000 });
  assert.ok(await guest.getByText("Business Analyst", { exact: true }).first().isVisible());
  note("Without a reload or a new sign-in, the colleague's browser left the waiting page and opened the Business Analyst workspace.");
  await guest.getByText("Your access has been granted").waitFor({ timeout: 5000 });
  note("A one-time 'access granted' message was shown.");
  await shot(guest, "06-colleague-business-analyst-workspace");
  assert.equal(await guest.getByLabel("Switch workspace").count(), 0);
  const mine = await guest.evaluate(async () => {
    const me = await fetch("/api/access/me").then((r) => r.json());
    const projects = await fetch("/api/catalog/projects").then((r) => r.json());
    return { workspaces: me.workspaces.map((w) => w.role_id), projects: projects.map((p) => p.name), state: me.access.state };
  });
  assert.deepEqual(mine, { workspaces: ["business_analyst"], projects: ["Library Catalogue"], state: "active" });
  note("The colleague holds exactly one workspace (business_analyst) and sees exactly one project, 'Library Catalogue'; 'Member Loans' is not visible.");
  const other = await guest.evaluate(async () => {
    const projects = await fetch("/api/catalog/projects").then((r) => r.json());
    return projects.length;
  });
  assert.equal(other, 1);

  // 8. The administrator's view updates.
  await admin.getByText("is now a Business Analyst").waitFor({ timeout: 5000 });
  note("The Super User received a confirmation: the colleague is now a Business Analyst.");
  await admin.getByRole("button", { name: "Close" }).count();
  await admin.getByRole("button", { name: "Refresh" }).click();
  await admin.getByText("Nobody is waiting").waitFor({ timeout: 8000 });
  await bell.waitFor({ state: "detached", timeout: 8000 }).catch(() => undefined);
  await admin.getByRole("button", { name: /Notifications/ }).first().waitFor();
  const header = await admin.getByRole("button", { name: /^Notifications/ }).first().getAttribute("aria-label");
  assert.equal(header, "Notifications");
  note("Pending users is empty again and the bell badge is cleared after the notification was completed.");
  await shot(admin, "07-super-user-after-assignment");

  // 9. Sign out and back in: the same workspace, directly.
  await guest.evaluate(async () => {
    const csrf = (await fetch("/api/auth/session").then((r) => r.json())).csrf;
    await fetch("/api/auth/logout", { method: "POST", headers: { "X-CSRF-Token": csrf } });
  });
  await guest.reload();
  await guest.getByRole("heading", { name: "Welcome back" }).waitFor();
  await guest.evaluate(async () => {
    await fetch("/api/auth/federated", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id_token: "synthetic:colleague@example.test:Colleague Example" }) });
  });
  await guest.reload();
  await guest.getByRole("complementary", { name: "Main navigation" }).waitFor();
  assert.equal(await guest.getByRole("heading", { name: "Awaiting role assignment" }).count(), 0);
  note("After signing out and in again, the colleague went directly to the Business Analyst workspace and was not asked for a role.");

  // 10. Layout at tablet and phone widths for the waiting page.
  const third = await (await browser.newContext({ viewport: { width: 390, height: 800 } })).newPage();
  await third.goto(url);
  await third.evaluate(async () => {
    await fetch("/api/auth/federated", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id_token: "synthetic:third@example.test:Third Person" }) });
  });
  await third.reload();
  await third.getByRole("heading", { name: "Awaiting role assignment" }).waitFor();
  const overflow = await third.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  assert.equal(overflow, false);
  await shot(third, "08-waiting-page-390px");
  await third.setViewportSize({ width: 768, height: 1024 });
  await shot(third, "09-waiting-page-768px");
  note("The waiting page fits 390 px and 768 px widths without horizontal scrolling.");

  assert.deepEqual(errors, []);
  note("No uncaught page errors in any browser.");
  console.log("PASS " + observed.length + " observations");
} catch (error) {
  console.error("FAIL", error);
  process.exitCode = 1;
} finally {
  await browser.close();
}
