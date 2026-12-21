// A long-lived Playwright tool, driven one validated command at a time by the worker.
// The page never supplies code or selectors. References expire on every observation.
import assert from "node:assert/strict";
import path from "node:path";
import { createInterface } from "node:readline";
import { chromium, devices } from "@playwright/test";
import { observer } from "./observe.mjs";
import { diagnostics } from "./diagnostics.mjs";

// A disposable copy is on this machine. An authorized test application is on the origins an administrator
// allowed, and nothing outside that list is ever requested. Its credentials are read here and go nowhere else.
const external = process.env.STUDIO_EXTERNAL ? JSON.parse(process.env.STUDIO_EXTERNAL) : null;
const { origin } = new URL(process.argv[2]);
const loopback = /^http:\/\/(127\.0\.0\.1|localhost):\d+$/;
const permitted = (value) => loopback.test(value) || /^https:\/\/[a-z0-9.-]+(:\d+)?$/.test(value);
const allowed = new Set(external ? external.origins : [origin]);
if (external) assert([...allowed].every(permitted) && allowed.has(origin));
else assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(origin));
const folder = process.env.STUDIO_TEST_EVIDENCE;
const mode = process.env.STUDIO_TEST_MODE;
const prefix = process.env.STUDIO_MARKER;
assert(/^[a-z0-9-]+$/.test(prefix));
const marks = new RegExp(prefix + "-\\d+", "g");
const identities = { analyst: "analyst@example.test", super_user: "su@example.test" };
// Outside what a test copy offers: refused, so the page handles it like any other refusal.
const outside = /^\/api\/(functional-tests|integrations|settings\/test|auth\/(?!session))/;
const writing = new Set(["POST", "PUT", "PATCH", "DELETE"]);
const reading = new Set(["GET", "HEAD", "OPTIONS"]);
const files = process.env.STUDIO_FILES === "1";
const secret = process.env.STUDIO_EXTERNAL_SECRET || "";
// The parts of an authorized application a run may visit. Empty means every page of its origins.
const prefixes = (external?.paths || []).map((prefix) => prefix.replace(/\/+$/, ""));
const inScope = (pathname) => !prefixes.length || prefixes.some((prefix) => pathname === prefix
  || pathname.startsWith(prefix + "/") || (prefix === "" && pathname === "/"));
const tracing = [];
// Where the application's own host names resolve to, and the addresses a response may come from.
const addresses = new Set(external?.addresses || []);
// Browser emulation of a phone or tablet: the screen, pixel ratio, touch and user agent of a Playwright device descriptor.
// It is the same browser engine, so it is not testing of a native application.
const DEVICES = { desktop: null, android: "Pixel 7", iphone: "iPhone 14", tablet: "iPad (gen 7)" };
const device = process.env.STUDIO_DEVICE || "desktop";
assert(Object.hasOwn(DEVICES, device) && (!DEVICES[device] || devices[DEVICES[device]]));
const profile = DEVICES[device] ? devices[DEVICES[device]] : {};
const emit = (row) => process.stdout.write(JSON.stringify(row) + "\n");
const watch = observer({ emit, mode, folder });
let step = null;
const inspect = diagnostics({ emit, origin, step: () => step });
const pages = new Map();
const traffic = new Map();
let page, actor, state, dialog, strayed = "";
let writes = [], records = [], waiting = [], refused = [];
const rules = external ? ["MAP * ~NOTFOUND", "EXCLUDE 127.0.0.1", "EXCLUDE localhost"] : [];
for (const [host, address] of Object.entries(external?.pins || {})) rules.unshift(`MAP ${host} ${address}`);
const browser = await chromium.launch({
  channel: process.env.STUDIO_BROWSER_CHANNEL || "msedge", headless: mode !== "visible",
  slowMo: mode === "headless" ? 0 : Number(process.env.STUDIO_TEST_SLOW_MO),
  args: ["--disable-background-networking", "--disable-sync", "--disable-extensions",
    ...(external ? ["--host-resolver-rules=" + rules.join(", ")] : [])],
});
emit({ event: "browser", headless: mode !== "visible", device });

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

/** Whether a request is the application talking to its own server, as opposed to loading the page. */
function calls(request, url) {
  if (!external) return url.pathname.startsWith("/api/") && !url.pathname.startsWith("/api/auth/") && !outside.test(url.pathname);
  return ["fetch", "xhr"].includes(request.resourceType()) || (request.isNavigationRequest() && request.method() !== "GET");
}

function answered(response) {
  const request = response.request();
  const url = new URL(request.url());
  if (!allowed.has(url.origin) || !calls(request, url)) return;
  const during = step, method = request.method(), status = response.status();
  waiting.push((async () => {
    if (external) {
      // A response must come from an address the administrator's host names resolved to.
      const from = await response.serverAddr().catch(() => null);
      if (from && !addresses.has(from.ipAddress) && !/^(127\.0\.0\.1|::1)$/.test(from.ipAddress)) strayed = from.ipAddress;
    }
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

/** Everything a page of the application is allowed to do passes through here. */
async function guard(context) {
  await context.routeWebSocket("**/*", (socket) => socket.close());
  await context.route("**/*", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const method = req.method();
    if (!allowed.has(url.origin) || url.username || url.password) {
      if (external) refused.push("outside " + url.origin);
      return route.abort();
    }
    if (external) {
      if (req.resourceType() === "document" && !inScope(url.pathname)) {
        refused.push("outside scope " + url.pathname);
        return route.abort();
      }
      // A change is made only where an administrator allowed that very request.
      // Signing in as the testing account is part of the authorization itself; nothing else is implied by it.
      const signsIn = external.auth?.method === "form" && method === "POST" && url.pathname === external.auth.login;
      const permitsIt = signsIn || (external.writes || []).some((rule) => rule.method === method && new RegExp("^(?:" + rule.path + ")$").test(url.pathname));
      if (!reading.has(method) && !permitsIt) {
        refused.push(method + " " + url.pathname);
        return route.abort("blockedbyclient");
      }
      const headers = external.auth?.method === "bearer" ? { ...req.headers(), authorization: "Bearer " + secret } : undefined;
      return route.continue(headers ? { headers } : undefined);
    }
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
}

/** The page of one signed-in account, with its watchers attached. */
async function install(context, role) {
  await guard(context);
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
  return tab;
}

const viewport = profile.viewport || { width: 1440, height: 900 };
const emulation = DEVICES[device] ? { userAgent: profile.userAgent, deviceScaleFactor: profile.deviceScaleFactor, isMobile: profile.isMobile, hasTouch: profile.hasTouch } : {};

async function switchTo(role, entry) {
  assert(/^\/[A-Za-z0-9_./~%-]*$/.test(entry) && !entry.startsWith("//") && (external || !entry.startsWith("/api")));
  if (external) return enter(entry);
  assert(Object.hasOwn(identities, role));
  if (!pages.has(role)) {
    const context = await browser.newContext({ acceptDownloads: false, serviceWorkers: "block", viewport, ...emulation });
    // Only this internal bootstrap can sign in. No cookie, password or header crosses the pipe.
    const login = await context.request.post(origin + "/api/auth/login", {
      data: { email: identities[role], password: process.env.STUDIO_TEST_PASSWORD },
      headers: { Origin: origin }, maxRedirects: 0,
    });
    assert(login.ok());
    const tab = await install(context, role);
    await tab.goto(origin + entry, { timeout: 15000 });
  }
  page = pages.get(role);
  actor = role;
  watch.activate(actor);
}

/** The one testing account of an authorized application. Signing in happens before anything is recorded. */
async function enter(entry) {
  if (!pages.has("tester")) {
    const auth = external.auth || { method: "none" };
    const options = { acceptDownloads: false, serviceWorkers: "block", viewport, ...emulation };
    if (auth.method === "basic") options.httpCredentials = { username: process.env.STUDIO_EXTERNAL_USER, password: secret, origin };
    if (auth.method === "form") {
      // A separate context, so that neither the sign-in page nor the account's credentials are ever recorded.
      const signin = await browser.newContext(options);
      await guard(signin);
      const tab = await signin.newPage();
      tab.setDefaultTimeout(8000);
      await tab.goto(origin + auth.login, { timeout: 15000 });
      await tab.getByLabel(auth.user_label, { exact: true }).fill(process.env.STUDIO_EXTERNAL_USER);
      await tab.getByLabel(auth.secret_label, { exact: true }).fill(secret);
      await tab.getByRole("button", { name: auth.submit_label, exact: true }).click();
      await tab.waitForLoadState("networkidle", { timeout: 10000 }).catch(() => {});
      assert(new URL(tab.url()).pathname !== auth.login, "sign-in refused");
      options.storageState = await signin.storageState();
      await signin.close();
    }
    if (process.env.STUDIO_VIDEO_DIR) options.recordVideo = { dir: process.env.STUDIO_VIDEO_DIR, size: { width: 960, height: 600 } };
    const context = await browser.newContext(options);
    if (process.env.STUDIO_TRACE) {
      await context.tracing.start({ screenshots: true, snapshots: true, sources: false });
      tracing.push(context);
    }
    const tab = await install(context, "tester");
    await tab.goto(origin + entry, { timeout: 15000 });
  }
  page = pages.get("tester");
  actor = "tester";
  watch.activate(actor);
}

/** Until requests have stopped for a moment. A page that never goes quiet is observed after the limit. */
async function settle(limit = 6000) {
  const flow = traffic.get(page);
  const until = Date.now() + limit;
  await page.waitForTimeout(250);
  while (Date.now() < until && (flow.open.size || Date.now() - flow.at < 400)) await page.waitForTimeout(100);
  await Promise.allSettled(waiting);
}

const selector = 'a[href],button,select,input,textarea,summary,[role="button"],[role="link"],[role="checkbox"],[role="tab"],[role="menuitem"]';
function observe({ selector, prefix, files }) {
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
    if (["password", "hidden"].includes(type) || (type === "file" && !files) || /secret|token|password|api.?key|one.time/i.test(
      [el.name, el.autocomplete, el.id, el.getAttribute("aria-label")].join(" "))) continue;
    const role = el.getAttribute("role") || (el.matches("textarea,input") ?
      ({ checkbox: "checkbox", radio: "radio", submit: "button", button: "button", number: "spinbutton", file: "file" }[type] || "textbox")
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
        || el.form?.getAttribute("aria-label") || el.closest("nav")?.getAttribute("aria-label"), 60),
      // The row a control belongs to, as its own text: what lets a removal be tried only on what the run created.
      row: clip(el.closest("tr,li,article,[role=row]")?.innerText, 160) };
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
  // The lists and tables the page shows, row by row: what lets one observation be compared with another. A row
  // is the text a person reads in it, nothing about how it is built.
  const structures = visible("ul,ol,table").filter((el) => !folded(el) && (!modal || modal.contains(el))
    && !el.closest('nav,[role="navigation"],header,footer,[role="banner"]')
    && !el.parentElement?.closest("ul,ol,table")).slice(0, 8).map((el) => {
    const table = el.tagName === "TABLE";
    const rows = table ? [...el.querySelectorAll("tr")].filter((r) => r.querySelector("td") && shown(r))
      : [...el.children].filter((c) => c.tagName === "LI" && shown(c));
    return { kind: table ? "table" : "list", rows: rows.slice(0, 40).map((r) => clip(r.innerText, 160)),
      count: rows.length, headers: table ? [...el.querySelectorAll("th")].slice(0, 12).map((h) => clip(h.innerText, 40)) : [] };
  });
  return { path: location.pathname + location.hash, heading: clip(modal?.getAttribute("aria-label") ||
      (modal || document).querySelector("h1,h2,h3")?.innerText || document.title),
    modal: !!modal, controls, structures,
    // What a person on a small screen meets: the page wider than the screen, and controls too small to touch.
    layout: { overflow: Math.max(0, document.documentElement.scrollWidth - document.documentElement.clientWidth), width: document.documentElement.clientWidth,
      small: all.filter((el) => shown(el) && !folded(el) && !(modal && !modal.contains(el))
        && (el.getBoundingClientRect().width < 24 || el.getBoundingClientRect().height < 24)).length }, rows: visible("tbody tr").length, text: clip(document.body.innerText, 4000),
    messages: visible('[role="alert"],[role="status"],[aria-live="polite"]').map((n) => clip(n.innerText, 160)).filter(Boolean).slice(-5) };
}

/** What a field holds and says about itself, read in the page. */
function fieldState(el) {
  const clip = (s) => (s || "").replace(/\s+/g, " ").trim().slice(0, 160);
  const shown = (n) => !!n && n.getClientRects().length > 0 && getComputedStyle(n).visibility !== "hidden";
  const say = (n) => (shown(n) ? clip(n.innerText || n.textContent) : "");
  const named = [el.getAttribute("aria-errormessage"), ...(el.getAttribute("aria-describedby") || "").split(" ")].filter(Boolean);
  let error = named.map((id) => say(document.getElementById(id))).find(Boolean) || "";
  if (!error) {
    const around = el.closest("label,fieldset,[class*='field' i],[class*='group' i],[class*='input' i]") || el.parentElement;
    const alerts = around ? [...around.querySelectorAll('[role="alert"],[class*="error" i],[class*="invalid" i],[class*="feedback" i]')] : [];
    error = alerts.map((n) => (n.contains(el) ? "" : say(n))).find(Boolean) || "";
  }
  const kind = ["valueMissing", "typeMismatch", "patternMismatch", "tooLong", "tooShort", "rangeUnderflow", "rangeOverflow",
    "stepMismatch", "badInput"].find((flag) => el.validity[flag]) || "";
  const value = el.type === "file" ? [...(el.files || [])].map((f) => f.name).join(", ")
    : el.matches("select") ? (el.options[el.selectedIndex]?.label || "") : el.value;
  return { value, error, invalid: !el.validity.valid || el.getAttribute("aria-invalid") === "true", problem: kind };
}

const capture = () => page.evaluate(observe, { selector, prefix, files });
const storage = () => page
  ? page.evaluate(() => JSON.stringify([{ ...localStorage }, { ...sessionStorage }])).catch(() => "") : "";

// Small, harmless files of each type. A size limit is tried by padding one with spaces.
const SAMPLES = {
  pdf: Buffer.from("%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Count 0/Kids[]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"),
  png: Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAHnOcQAAAAABJRU5ErkJggg==", "base64"),
  jpg: Buffer.from("/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA=", "base64"),
  gif: Buffer.from("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7", "base64"),
  txt: Buffer.from("synthetic test file\n"),
  csv: Buffer.from("a,b\n1,2\n"),
};
function sample(kind, size) {
  const base = SAMPLES[kind] || Buffer.from("synthetic");
  if (!size) return base;
  return size >= base.length ? Buffer.concat([base, Buffer.alloc(size - base.length, 0x20)]) : Buffer.alloc(size, 0x20);
}

/** The control of an observation, found again by what it is called, and only if it is still the same one. */
async function bind(item) {
  const indexed = page.locator(selector).nth(item.index);
  const accessible = item.role === "file" ? null : page.getByRole(item.role, { name: item.name, exact: true });
  const locator = accessible && await accessible.count() === 1 && await accessible.and(indexed).count() === 1 ? accessible : indexed;
  const handle = await locator.elementHandle({ timeout: 800 });
  if (!handle || !(await handle.isVisible()) || !(await handle.isEnabled())) throw new Error("stale");
  return handle;
}

/** The text other controls show now. Read by index, because a filled-in field may have no label of its own. */
async function values(indices) {
  const out = {};
  for (const index of (indices || []).slice(0, 10)) {
    assert(Number.isInteger(index) && index >= 0);
    out[index] = await page.locator(selector).nth(index).evaluate((el) => (el.matches("select")
      ? (el.options[el.selectedIndex]?.label || "") : (el.value ?? el.innerText ?? "")).toString().trim().slice(0, 160)).catch(() => null);
  }
  return out;
}

async function act(c) {
  if (c.tool === "switch") return switchTo(c.actor, c.entry);
  if (c.tool === "return") {
    // Only an address this run has already observed, on the test copy itself.
    await switchTo(c.actor, c.entry);
    assert(/^\/(?!\/)/.test(c.path) && (external || !c.path.startsWith("/api")));
    const to = new URL(origin + c.path);
    assert(to.origin === origin);
    await page.goto(to.href, { timeout: 10000 });
    return;
  }
  assert(allowed.has(new URL(page.url()).origin));
  if (c.tool === "inspect") {
    // No API response body is returned to the model. Only the fixture comparison leaves this page.
    assert(!external);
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
  if (c.tool === "open") {
    // A page of the authorized application, by path, for a test that starts from a known place.
    assert(external && /^\/(?!\/)[A-Za-z0-9_./~%-]*$/.test(c.path) && inScope(c.path));
    return page.goto(origin + c.path, { timeout: 15000 });
  }
  if (c.tool === "refresh") return page.reload({ timeout: 10000 });
  if (c.tool === "back") return page.goBack({ timeout: 10000 });
  if (c.tool === "dismiss" && state.modal) return page.keyboard.press("Escape");
  if (c.tool === "read") {
    assert(!external && /^\/api\/[a-z0-9/-]+$/.test(c.path));
    return page.evaluate(async (p) => (await fetch(p, { redirect: "error", cache: "no-store" })).status, c.path);
  }
  await page.evaluate(() => { window.__ftInvalid = 0; });
  const item = state.controls.find((el) => el.index === c.index);
  const fresh = await capture();
  const current = fresh.controls.find((el) => el.index === c.index);
  if (!item || !current || current.disabled || JSON.stringify(current) !== JSON.stringify(item)
    || state.path !== fresh.path || state.modal !== fresh.modal) throw new Error("stale");
  const handle = await bind(item);
  // A click moves the real mouse by itself; take it to a field too, so someone watching can follow.
  if (mode !== "headless" && ["fill", "select", "try", "upload"].includes(c.tool)) {
    await handle.scrollIntoViewIfNeeded({ timeout: 800 }).catch(() => {});
    const box = await handle.boundingBox().catch(() => null);
    if (box) await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  }
  if (c.tool === "fill") {
    await handle.fill(c.value);
    return { field: handle };
  } else if (c.tool === "select") await handle.selectOption({ index: c.option });
  else if (c.tool === "try" || c.tool === "upload") {
    // A value is put in the way a person would put it in, so the field's own length limit applies, and the
    // field is left, so that what is checked only when it loses focus is checked too.
    const send = c.send ? state.controls.find((el) => el.index === c.send.index && el.role === "button") : null;
    if (c.send && !send) throw new Error("stale");
    const before = await handle.evaluate(fieldState);
    if (c.tool === "try") {
      assert(typeof c.value === "string" && c.value.length <= 300);
      await handle.fill("");
      if (c.value && /^(date|time|datetime-local|month|week|color|range)$/.test(item.type)) await handle.fill(c.value);
      else if (c.value) {
        await handle.focus();
        await page.keyboard.insertText(c.value);
      }
      await page.keyboard.press("Tab");
    } else {
      const file = c.file;
      assert(file && /^[A-Za-z0-9._-]{1,80}$/.test(file.name) && Number.isInteger(file.size) && file.size >= 0
        && file.size <= 6 * 1024 * 1024 && /^[a-z]+\/[a-z0-9.+-]+$/.test(file.type) && /^[a-z0-9]{1,8}$/.test(file.kind));
      await handle.setInputFiles({ name: file.name, mimeType: file.type, buffer: sample(file.kind, file.size) });
    }
    await settle(2500);
    const after = await handle.evaluate(fieldState).catch(() => null);
    const trial = {
      typed: c.tool === "try" ? c.value : c.file.name, kept: after ? after.value : null,
      error: after && after.error !== before.error ? after.error : "", invalid: !!after?.invalid,
      problem: after?.problem || "", was_invalid: before.invalid, watched: await values(c.watch), attempted: false,
    };
    const signal = trial.kept !== trial.typed || trial.error || trial.invalid;
    if (send && (c.send.when === "always" || (c.send.when === "quiet" && !signal))) {
      await page.evaluate(() => { window.__ftInvalid = 0; });
      await (await bind(send)).click();
      trial.attempted = true;
    }
    return { field: handle, trial };
  } else if (["submit", "click", "toggle", "navigate"].includes(c.tool)) await handle.click();
  else throw new Error("unsupported");
}

async function dispatch(command) {
  step = command.step;
  writes = [];
  records = [];
  waiting = [];
  refused = [];
  dialog = null;
  let error = "", status = null, field = null, scope = null, trial = null;
  const kept = await storage();
  try {
    const result = await act(command);
    if (typeof result === "number") status = result;
    if (result?.scope) scope = { ...result.scope, visible: result.visible };
    if (result?.field) field = result.field;
    if (result?.trial) trial = result.trial;
  } catch {
    if (!page || page.isClosed() || !browser.isConnected() || command.tool === "switch") throw new Error("browser lost");
    error = "Action unavailable or stale. Inspect the new page.";
  }
  const validation = (command.tool === "submit" || trial?.attempted) && await page.evaluate(() => window.__ftInvalid > 0).catch(() => false);
  await page.waitForLoadState("domcontentloaded", { timeout: 2000 }).catch(() => {});
  await settle();
  if (strayed || !allowed.has(new URL(page.url()).origin)) throw new Error("outside target");
  if (external && !inScope(new URL(page.url()).pathname)) {
    // A page change that never reached the network still leaves the authorized part of the application.
    refused.push("outside scope " + new URL(page.url()).pathname);
    error = "The action left the part of the application that may be tested.";
    await page.goBack({ timeout: 8000 }).catch(() => {});
    await page.goto(origin + (external.entry || "/"), { timeout: 10000 }).catch(() => {});
  }
  state = await capture();
  const matches = field && await field.evaluate((input, value) => input.isConnected && input.value === value,
    command.value).catch(() => false);
  await inspect.snapshot(actor, page);
  await inspect.flush();
  const screenshot = "observation-" + step + ".png";
  await page.screenshot({ path: path.join(folder, screenshot), animations: "disabled",
    mask: [page.locator('input[type="password"],[data-sensitive],input[autocomplete="one-time-code"],input[autocomplete^="cc-"]'
      + (external?.mask_personal ? ',input[type="tel"],input[autocomplete="tel"],input[autocomplete="email"],input[type="email"]' : ""))] });
  emit({ event: "observed", ...state, actor, screenshot, error, status, dialog, matches, validation, scope, trial,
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
  // A trace is written only here, for the worker to rewrite without secrets. A failure leaves none.
  for (const context of tracing) await context.tracing.stop({ path: process.env.STUDIO_TRACE }).catch(() => {});
  await browser.close().catch(() => {});
}
