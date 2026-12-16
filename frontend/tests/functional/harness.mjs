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
import { observer } from "./observe.mjs";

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
const mode = ["live", "visible"].includes(process.env.STUDIO_TEST_MODE) ? process.env.STUDIO_TEST_MODE : "headless";
const slowMo = Math.min(2000, Number(process.env.STUDIO_TEST_SLOW_MO) || 0);
const watch = observer({ mode, folder: evidence, emit });
const consoleErrors = [];
const failedRequests = [];
const keep = (list, line) => { if (list.length < 40) list.push(line.slice(0, 400)); };
let closing = false;
let crashed = false;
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

/** The browser went away: nothing after this says anything about the application. */
async function lost() {
  await new Promise((resolve) => setTimeout(resolve, 200)); // the disconnect can arrive after the error
  return crashed || !browser.isConnected() || [...pages.values()].some((p) => p.isClosed());
}

async function giveUp() {
  if (inProgress) emit({ ...current, status: "stopped", duration_ms: Date.now() - inProgress });
  emit({ event: "crashed" });
  watch.stop();
  closing = true;
  await saveTraces();
  await browser.close().catch(() => undefined);
  process.exit(4);
}

export async function step(step_id, title, actor, body) {
  if (stopping) await forever();
  watch.activate(actor);
  current = { event: "step", seq: ++sequence, step_id, title, actor, observations: [], screenshots: [] };
  emit({ ...current, event: "step_started" });
  const started = (inProgress = Date.now());
  try {
    await body(pages.get(actor));
    if (stopping) await forever();
    emit({ ...current, status: "passed", duration_ms: Date.now() - started });
    emit({ event: "action", actor, action: "assert", element: title, status: "passed" });
    inProgress = null;
  } catch (error) {
    if (stopping) await forever(); // interrupted, not failed
    if (await lost()) await giveUp();
    emit({ event: "action", actor, action: "assert", element: title, status: "failed" });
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
  await watch.prepare(context, actor);
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  page.on("console", (m) => {
    if (m.type() !== "error") return;
    process.stderr.write(`${actor} console: ${m.text()}\n`);
    keep(consoleErrors, `${actor}: ${m.text()}`);
  });
  // Only the application's own requests: anything else is blocked here and says nothing about it.
  page.on("requestfailed", (r) => {
    if (new URL(r.url()).origin === origin)
      keep(failedRequests, `${actor}: ${r.method()} ${new URL(r.url()).pathname} ${r.failure()?.errorText}`);
  });
  page.on("response", (r) => {
    if (r.status() >= 400 && new URL(r.url()).origin === origin) keep(failedRequests, `${actor}: ${r.request().method()} ${new URL(r.url()).pathname} answered ${r.status()}`);
  });
  page.on("crash", () => { crashed = true; });
  page.on("close", () => { if (!closing) crashed = true; });
  page.on("pageerror", (e) => pageErrors.push(`${actor}: ${e.message}`));
  page.on("response", (r) => { if (r.status() >= 500) serverErrors.push(`${actor}: ${r.status()} ${new URL(r.url()).pathname}`); });
  pages.set(actor, page);
  await watch.attach(context, actor, page);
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
  closing = true;
  watch.stop();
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
  const options = { channel: process.env.STUDIO_BROWSER_CHANNEL || "msedge", slowMo };
  let headless = mode !== "visible";
  let why;
  try {
    browser = await chromium.launch({ ...options, headless });
  } catch (error) {
    if (headless) throw error;
    headless = true;
    why = "A browser window could not be opened; the live preview is used instead.";
    browser = await chromium.launch({ ...options, headless });
  }
  browser.on("disconnected", () => { if (!closing) crashed = true; });
  emit({ event: "browser", headless, note: why });
  process.stdin.setEncoding("utf8");
  process.stdin.on("data", (text) => { if (text.includes("stop")) void stop(); });
  process.stdin.on("end", () => void stop()); // nobody is left to read the result
  let status = "failed";
  try {
    await body();
    status = "passed";
  } catch (error) {
    process.stderr.write(String(error.stack || error) + "\n");
    if (!stopping && (await lost())) await giveUp();
    process.exitCode = 1;
  } finally {
    if (stopping) await forever();
    watch.stop();
    closing = true;
    await saveTraces();
    emit({ event: "result", status, page_errors: pageErrors, server_errors: serverErrors,
      console_errors: consoleErrors, failed_requests: failedRequests });
    await browser.close();
    process.stdin.destroy();
  }
}
