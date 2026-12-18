// A long-lived Playwright tool, driven one validated command at a time by the worker.
// The page never supplies code or selectors. References expire on every observation.
import assert from "node:assert/strict";
import path from "node:path";
import { createInterface } from "node:readline";
import { chromium } from "@playwright/test";
import { observer } from "./observe.mjs";
import { diagnostics } from "./diagnostics.mjs";

const { origin } = new URL(process.argv[2]);
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin));
const folder = process.env.STUDIO_TEST_EVIDENCE;
const mode = process.env.STUDIO_TEST_MODE;
const prefix = process.env.STUDIO_MARKER;
assert(/^[a-z0-9-]+$/.test(prefix));
const marks = new RegExp(prefix + "-\\d+", "g");
const identities = { analyst: "analyst@example.test", super_user: "su@example.test" };
// Outside what a test copy offers: refused, so the page handles it like any other refusal.
const outside = /^\/api\/(functional-tests|integrations|settings\/test|auth\/(?!session))/;
const writing = new Set(["POST", "PUT", "PATCH", "DELETE"]);
const emit = (row) => process.stdout.write(JSON.stringify(row) + "\n");
const watch = observer({ emit, mode, folder });
let step = null;
const inspect = diagnostics({ emit, origin, step: () => step });
const pages = new Map();
const traffic = new Map();
let page, actor, state, dialog;
let writes = [], records = [], reading = [], refused = [];
const browser = await chromium.launch({
  channel: process.env.STUDIO_BROWSER_CHANNEL || "msedge", headless: mode !== "visible",
  slowMo: mode === "headless" ? 0 : Number(process.env.STUDIO_TEST_SLOW_MO),
  args: ["--disable-background-networking", "--disable-sync", "--disable-extensions"],
});
emit({ event: "browser", headless: mode !== "visible" });

/** Named records in a response, with their identifiers. Nothing else of a body leaves this process. */
function collect(value, from, nested = false, depth = 0) {
  if (records.length >= 300 || depth > 4 || !value || typeof value !== "object") return;
  if (Array.isArray(value)) return value.slice(0, 100).forEach((item) => collect(item, from, nested, depth + 1));
  const ids = Object.fromEntries(Object.entries(value)
    .filter(([key, item]) => key.endsWith("_id") && typeof item === "string").slice(0, 8));
  const row = { path: from, ids, nested };
  for (const key of ["name", "title"]) if (typeof value[key] === "string") row[key] = value[key].slice(0, 200);
  // What sits inside a named record is something else: its ids also name the record around it.
  const named = Object.keys(ids).length > 0 && ("name" in row || "title" in row);
  if (named) records.push(row);
  Object.values(value).forEach((item) => collect(item, from, nested || named, depth + 1));
}

function answered(response) {
  const request = response.request();
  const url = new URL(request.url());
  if (url.origin !== origin || !url.pathname.startsWith("/api/") || url.pathname.startsWith("/api/auth/")
    || outside.test(url.pathname)) return;
  const during = step, method = request.method(), status = response.status();
  reading.push((async () => {
    const json = (response.headers()["content-type"] || "").includes("json")
      ? await response.json().catch(() => null) : null;
    if (during !== step) return;
    if (writing.has(method)) {
      // Only whether a value typed by this run was sent, never the body.
      const sent = (request.postData() || "").toLowerCase();
      const said = (keys) => status === 201 || keys.some((key) => json?.[key] === true);
      writes.push({ method, path: url.pathname, status, marks: [...new Set(sent.match(marks) || [])],
        stored: said(["saved", "created", "updated"]),
        ack: said(["accepted", "success", "saved", "created", "updated"]) });
    } else if (method === "GET" && status < 300) collect(json, url.pathname);
  })().catch(() => {}));
}

async function switchTo(role, entry) {
  assert(Object.hasOwn(identities, role) && /^\/[a-z0-9/-]*$/.test(entry) && !entry.startsWith("/api"));
  if (!pages.has(role)) {
    const context = await browser.newContext({ acceptDownloads: false, serviceWorkers: "block", viewport: { width: 1440, height: 900 } });
    // Only this internal bootstrap can sign in. No cookie, password or header crosses the pipe.
    const login = await context.request.post(origin + "/api/auth/login", {
      data: { email: identities[role], password: process.env.STUDIO_TEST_PASSWORD },
      headers: { Origin: origin }, maxRedirects: 0,
    });
    assert(login.ok());
    await context.routeWebSocket("**/*", (socket) => socket.close());
    await context.route("**/*", async (route) => {
      const req = route.request();
      const url = new URL(req.url());
      if (url.origin !== origin || url.username || url.password) return route.abort();
      if (outside.test(url.pathname)) {
        refused.push(url.pathname);
        return route.fulfill({ status: 403, contentType: "application/json",
          body: JSON.stringify({ detail: "Not available in this test copy." }) });
      }
      if (!req.isNavigationRequest()) return route.continue();
      if (url.pathname.startsWith("/api/") || req.method() !== "GET") return route.abort();
      const response = await route.fetch({ maxRedirects: 0 });
      if (response.status() >= 300 && response.status() < 400) return route.abort();
      await route.fulfill({ response, headers: { ...response.headers(),
        "content-security-policy": "default-src 'self'; connect-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; frame-src 'none'; form-action 'self'; base-uri 'none'" } });
    });
    await context.addInitScript(() => {
      const shield = new CSSStyleSheet();
      shield.replaceSync('[data-sensitive] { visibility: hidden !important; }');
      document.adoptedStyleSheets = [...document.adoptedStyleSheets, shield];
      window.__ftInvalid = 0;
      addEventListener("invalid", () => { window.__ftInvalid++; }, true);
    });
    await watch.prepare(context, role);
    const tab = await context.newPage();
    tab.setDefaultTimeout(3500);
    const flow = { open: new Set(), at: Date.now() };
    traffic.set(tab, flow);
    tab.on("request", (req) => { flow.open.add(req); flow.at = Date.now(); });
    const done = (req) => { flow.open.delete(req); flow.at = Date.now(); };
    tab.on("requestfinished", done);
    tab.on("requestfailed", done);
    tab.on("response", answered);
    tab.on("popup", (popup) => popup.close().catch(() => {}));
    tab.on("dialog", async (d) => { dialog = d.type(); await d.dismiss().catch(() => {}); });
    await watch.attach(context, role, tab);
    await inspect.attach(context, role, tab);
    pages.set(role, tab);
    await tab.goto(origin + entry, { timeout: 15000 });
  }
  page = pages.get(role);
  actor = role;
  watch.activate(actor);
}

/** Until requests have stopped for a moment. A page that never goes quiet is observed after the limit. */
async function settle(limit = 6000) {
  const flow = traffic.get(page);
  const until = Date.now() + limit;
  await page.waitForTimeout(250);
  while (Date.now() < until && (flow.open.size || Date.now() - flow.at < 400)) await page.waitForTimeout(100);
  await Promise.allSettled(reading);
}

const selector = 'a[href],button,select,input,textarea,summary,[role="button"],[role="link"],[role="checkbox"],[role="tab"],[role="menuitem"]';
function observe({ selector, prefix }) {
  const clip = (s, n = 90) => (s || "").replace(/\s+/g, " ").trim().slice(0, n);
  const shown = (el) => el.getClientRects().length && getComputedStyle(el).visibility === "visible"
    && !el.closest('[hidden],[inert],[aria-hidden="true"],[data-sensitive]');
  // A closed section keeps its boxes in the layout, so its contents have to be ruled out by hand.
  const folded = (el) => {
    for (let node = el; node.parentElement; node = node.parentElement)
      if (node.parentElement.tagName === "DETAILS" && !node.parentElement.open && node.tagName !== "SUMMARY") return true;
    return false;
  };
  const visible = (q) => [...document.querySelectorAll(q)].filter(shown);
  const modal = visible('dialog[open],[role="dialog"],[role="alertdialog"]').at(-1);
  const forms = [...document.forms];
  // The frame around every page: declared navigation and the page banner.
  const frame = (el) => {
    if (el.closest('nav,[role="navigation"],aside[aria-label*="navigation" i]')) return true;
    const top = el.closest('header,[role="banner"]');
    return !!top && (top.getAttribute("role") === "banner" || !top.closest("main,article,aside,section,[role=main]"));
  };
  const controls = [];
  const all = [...document.querySelectorAll(selector)];
  for (const [index, el] of all.entries()) {
    if (!shown(el) || folded(el) || (modal && !modal.contains(el)) || controls.length >= 80) continue;
    const type = el.type || "";
    if (["file", "password", "hidden"].includes(type) || /secret|token|password|api.?key|one.time/i.test(
      [el.name, el.autocomplete, el.id, el.getAttribute("aria-label")].join(" "))) continue;
    const role = el.getAttribute("role") || (el.matches("textarea,input") ?
      ({ checkbox: "checkbox", radio: "radio", submit: "button", button: "button", number: "spinbutton" }[type] || "textbox")
      : el.matches("select") ? "combobox" : el.matches("a") ? "link" : "button");
    const name = clip(el.getAttribute("aria-label") || (el.getAttribute("aria-labelledby") || "").split(" ")
      .map((id) => document.getElementById(id)?.innerText).join(" ").trim()
      || el.labels?.[0]?.innerText || el.getAttribute("placeholder")
      || (role !== "combobox" && el.innerText) || el.title || el.name || el.id);
    if (!name || /password|secret|api.?key|token/i.test(name)) continue;
    // Never offer to disable the accounts this run signs in with.
    if (/deactivat|suspend|disable|remove|delete|revoke|demote|retire/i.test(name)
      && /(analyst|su)@example\.test/i.test(el.closest("tr,li,article,[role=row]")?.innerText || "")) continue;
    const form = forms.indexOf(el.form);
    const item = { index, role, name, type, form, chrome: frame(el),
      disabled: el.matches(':disabled,[aria-disabled="true"]') || !!el.readOnly,
      context: clip(el.closest("tr")?.innerText || el.closest("fieldset")?.querySelector("legend")?.innerText
        || el.form?.getAttribute("aria-label") || el.closest("nav")?.getAttribute("aria-label"), 60) };
    if (el.matches("a")) {
      const dest = new URL(el.href, location.href);
      if (dest.origin !== location.origin || dest.username || dest.password || dest.pathname.startsWith("/api/")
        || dest.search || el.download || el.target === "_blank") continue;
      item.to = dest.pathname + dest.hash;
    }
    if (el.matches("input,textarea,select")) {
      const problem = ["valueMissing", "typeMismatch", "patternMismatch", "tooLong", "tooShort", "rangeUnderflow",
        "rangeOverflow", "stepMismatch", "badInput"].find((flag) => el.validity[flag]) || "";
      Object.assign(item, { problem, required: !!el.required, invalid: !el.validity.valid || el.getAttribute("aria-invalid") === "true",
        filled: !!el.value, synthetic: !!el.value && el.value.startsWith(prefix),
        min: el.min || "", max: el.max || "", limit: el.maxLength, minimum: el.minLength });
    }
    if (el.matches("summary")) item.disclosure = true;
    if (role === "checkbox" || role === "radio") item.checked = el.checked ?? (el.getAttribute("aria-checked") === "true");
    if (el.matches("select")) {
      item.selected = el.selectedIndex;
      item.current = clip(el.options[el.selectedIndex]?.label || "", 45);
      item.options = [...el.options].slice(0, 20).flatMap((o, i) => o.disabled || !o.value ? [] : [{ i, label: clip(o.label, 45) }]);
    }
    controls.push(item);
  }
  return { path: location.pathname + location.hash, heading: clip(modal?.getAttribute("aria-label") ||
      (modal || document).querySelector("h1,h2,h3")?.innerText || document.title),
    modal: !!modal, controls, rows: visible("tbody tr").length, text: clip(document.body.innerText, 4000),
    messages: visible('[role="alert"],[role="status"],[aria-live="polite"]').map((n) => clip(n.innerText, 160)).filter(Boolean).slice(-5) };
}

const capture = () => page.evaluate(observe, { selector, prefix });
const storage = () => page
  ? page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }])).catch(() => "") : "";

async function act(c) {
  if (c.tool === "switch") return switchTo(c.actor, c.entry);
  if (c.tool === "return") {
    // Only an address this run has already observed, on the test copy itself.
    await switchTo(c.actor, c.entry);
    assert(/^\/(?!\/)/.test(c.path) && !c.path.startsWith("/api"));
    const to = new URL(origin + c.path);
    assert(to.origin === origin);
    await page.goto(to.href, { timeout: 10000 });
    return;
  }
  assert(new URL(page.url()).origin === origin);
  if (c.tool === "inspect") {
    // No API response body is returned to the model. Only the fixture comparison leaves this page.
    const scope = await page.evaluate(async (project) => {
      const response = await fetch("/api/catalog/projects", { redirect: "error", cache: "no-store" });
      if (!response.ok) return null;
      const rows = await response.json();
      if (!Array.isArray(rows)) return null;
      return { count: rows.length, allowed: rows.every((r) => r.project_id === project),
        present: rows.some((r) => r.project_id === project) };
    }, process.env.STUDIO_PRIMARY_PROJECT);
    const visible = await page.getByText(process.env.STUDIO_PROJECT_NAME, { exact: true }).first().isVisible();
    return { scope, visible };
  }
  if (c.tool === "refresh") return page.reload({ timeout: 10000 });
  if (c.tool === "back") return page.goBack({ timeout: 10000 });
  if (c.tool === "dismiss" && state.modal) return page.keyboard.press("Escape");
  if (c.tool === "read") {
    assert(/^\/api\/[a-z0-9/-]+$/.test(c.path));
    return page.evaluate(async (p) => (await fetch(p, { redirect: "error", cache: "no-store" })).status, c.path);
  }
  await page.evaluate(() => { window.__ftInvalid = 0; });
  const item = state.controls.find((el) => el.index === c.index);
  const fresh = await capture();
  const current = fresh.controls.find((el) => el.index === c.index);
  if (!item || !current || current.disabled || JSON.stringify(current) !== JSON.stringify(item)
    || state.path !== fresh.path || state.modal !== fresh.modal) throw new Error("stale");
  const accessible = page.getByRole(item.role, { name: item.name, exact: true });
  const indexed = page.locator(selector).nth(item.index);
  const locator = await accessible.count() === 1 && await accessible.and(indexed).count() === 1 ? accessible : indexed;
  const handle = await locator.elementHandle({ timeout: 800 });
  if (!handle || !(await handle.isVisible()) || !(await handle.isEnabled())) throw new Error("stale");
  // A click moves the real mouse by itself; take it to a field too, so someone watching can follow.
  if (mode !== "headless" && ["fill", "select"].includes(c.tool)) {
    await handle.scrollIntoViewIfNeeded({ timeout: 800 }).catch(() => {});
    const box = await handle.boundingBox().catch(() => null);
    if (box) await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  }
  if (c.tool === "fill") {
    await handle.fill(c.value);
    return { field: handle };
  } else if (c.tool === "select") await handle.selectOption({ index: c.option });
  else if (["submit", "click", "toggle", "navigate"].includes(c.tool)) await handle.click();
  else throw new Error("unsupported");
}

async function dispatch(command) {
  step = command.step;
  writes = [];
  records = [];
  reading = [];
  refused = [];
  dialog = null;
  let error = "", status = null, field = null, scope = null;
  const kept = await storage();
  try {
    const result = await act(command);
    if (typeof result === "number") status = result;
    if (result?.scope) scope = { ...result.scope, visible: result.visible };
    if (result?.field) field = result.field;
  } catch {
    if (!page || page.isClosed() || !browser.isConnected() || command.tool === "switch") throw new Error("browser lost");
    error = "Action unavailable or stale. Inspect the new page.";
  }
  const validation = command.tool === "submit" && await page.evaluate(() => window.__ftInvalid > 0).catch(() => false);
  await page.waitForLoadState("domcontentloaded", { timeout: 2000 }).catch(() => {});
  await settle();
  if (new URL(page.url()).origin !== origin) throw new Error("outside target");
  state = await capture();
  const matches = field && await field.evaluate((input, value) => input.isConnected && input.value === value,
    command.value).catch(() => false);
  await inspect.snapshot(actor, page);
  await inspect.flush();
  const screenshot = "observation-" + step + ".png";
  await page.screenshot({ path: path.join(folder, screenshot), animations: "disabled",
    mask: [page.locator('input[type="password"],[data-sensitive],input[autocomplete="one-time-code"]')] });
  emit({ event: "observed", ...state, actor, screenshot, error, status, dialog, matches, validation, scope,
    writes, records, blocked: [...new Set(refused)], client_storage: kept !== "" && kept !== await storage() });
}

try {
  for await (const line of createInterface({ input: process.stdin })) {
    const command = JSON.parse(line);
    assert(/^A\d+$/.test(command.step));
    await dispatch(command);
  }
} catch {
  emit({ event: "crashed" });
} finally {
  watch.stop();
  await browser.close().catch(() => {});
}
