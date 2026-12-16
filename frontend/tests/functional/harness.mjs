// What every scenario script shares: the run's contract with backend.functional_testing.
//
// Started with the application URL as its argument. Every step is reported as one JSON line;
// evidence is written to STUDIO_TEST_EVIDENCE. Traces go to its raw/ folder as recorded, so the
// runner can remove credentials before keeping them. A "stop" line on standard input, or the input
// closing because the runner went away, saves what can be saved and ends the script. The browser
// may reach only the application under test.
import assert from "node:assert/strict";
import path from "node:path";
import { chromium, expect as baseExpect } from "@playwright/test";

// Anything read from the screen is asserted with a retrying expectation: a list or summary that is
// still loading is not a failure, one that never becomes right is.
export const expect = baseExpect.configure({ timeout: 15000 });
export { assert };

export const url = process.argv[2];
const evidence = process.env.STUDIO_TEST_EVIDENCE;
export const password = process.env.STUDIO_TEST_PASSWORD;
assert.ok(url && evidence && password, "started by backend.functional_testing only");
assert.ok(["127.0.0.1", "localhost"].includes(new URL(url).hostname), "only a loopback application");

const emit = (event) => process.stdout.write(JSON.stringify(event) + "\n");
const pages = new Map(); // actor -> page
const contexts = new Map(); // actor -> browser context, one trace each
const pageErrors = [];
const serverErrors = [];
let browser = null;
let sequence = 0;
let current = null;
let inProgress = null; // when the step now running started
let stopping = false;
const forever = () => new Promise(() => {}); // the stop handler ends the process

export const note = (text) => current.observations.push(text);

export async function shot(actor, name) {
  const file = `${String(sequence).padStart(2, "0")}-${name}.png`;
  await pages.get(actor).screenshot({ path: path.join(evidence, file), fullPage: true, animations: "disabled" });
  current.screenshots.push(file);
}

export async function step(step_id, title, actor, body) {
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

/** A person with their own cookie jar and trace. */
export async function join(actor, viewport = { width: 1440, height: 900 }) {
  const context = await browser.newContext({ viewport });
  const origin = new URL(url).origin;
  await context.route((target) => target.protocol.startsWith("http") && target.origin !== origin, (route) => route.abort());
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

export const navigation = (page) => page.getByRole("complementary", { name: "Main navigation" });
export const go = (page, name) => navigation(page).getByRole("button", { name, exact: true }).click();

export async function signIn(page, email) {
  await page.goto(url);
  await page.getByRole("textbox", { name: "Email" }).fill(email);
  await page.getByRole("textbox", { name: "Password" }).fill(password);
  await page.getByRole("button", { name: "Sign In", exact: true }).click();
  await navigation(page).waitFor();
}

/** A request made from inside a signed-in page, with that page's cookies and CSRF token. */
export const api = (page, method, route, body) =>
  page.evaluate(async ([method, route, body]) => {
    const csrf = (await fetch("/api/auth/session").then((r) => r.json())).csrf;
    const r = await fetch("/api" + route, {
      method, headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf ?? "" },
      body: body ? JSON.stringify(body) : undefined,
    });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, [method, route, body ?? null]);

export const projectNames = async (page) => (await api(page, "GET", "/catalog/projects")).body.map((p) => p.name).sort();

async function saveTraces() {
  for (const [actor, context] of contexts) {
    contexts.delete(actor);
    await context.tracing
      .stop({ path: path.join(evidence, "raw", `trace-${actor}.zip`) })
      .catch((error) => process.stderr.write(`trace for ${actor} not saved: ${error.message}\n`));
  }
}

async function stop() {
  if (stopping) return;
  stopping = true;
  if (inProgress) {
    for (const who of pages.keys()) await shot(who, `stopped-${current.step_id}-${who}`).catch(() => undefined);
    emit({ ...current, status: "stopped", duration_ms: Date.now() - inProgress });
  }
  await saveTraces();
  await browser?.close().catch(() => undefined);
  process.exit(3);
}

/** Run one scenario's steps and report the outcome. */
export async function run(body) {
  browser = await chromium.launch({ channel: process.env.STUDIO_BROWSER_CHANNEL || "msedge" });
  process.stdin.setEncoding("utf8");
  process.stdin.on("data", (text) => { if (text.includes("stop")) void stop(); });
  process.stdin.on("end", () => void stop()); // nobody is left to read the result
  let status = "failed";
  try {
    await body();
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
}
