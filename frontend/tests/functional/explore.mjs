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
const identities = { analyst: "analyst@example.test", super_user: "su@example.test" };
const emit = (row) => process.stdout.write(JSON.stringify(row) + "\n");
const watch = observer({ emit, mode, folder });
let step = null;
const inspect = diagnostics({ emit, origin, step: () => step });
const pages = new Map();
let page, actor, state, dialog, marker;
const writes = new WeakMap();
let receipts = [];
let outcome = null;
const browser = await chromium.launch({
  channel: process.env.STUDIO_BROWSER_CHANNEL || "msedge", headless: mode !== "visible",
  slowMo: mode === "headless" ? 0 : Number(process.env.STUDIO_TEST_SLOW_MO),
  args: ["--disable-background-networking", "--disable-sync", "--disable-extensions"],
});
emit({ event: "browser", headless: mode !== "visible" });

async function switchTo(role, entry) {
  assert(Object.hasOwn(identities, role) && ["/", "/lab"].includes(entry));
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
      if (url.origin !== origin || url.username || url.password
        || /^\/api\/(functional-tests|integrations|settings\/test|auth\/(?!session))/.test(url.pathname))
        return route.abort();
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
    // Compare only a generated synthetic name. No body, project key or credential is emitted.
    tab.on("request", (req) => {
      const url = new URL(req.url());
      if (req.method() !== "POST" || url.origin !== origin || !/^\/api\/(catalog\/(projects|features|releases)|organization\/portfolios)$/.test(url.pathname)) return;
      try {
        const data = req.postDataJSON();
        if (marker && data?.name === marker) writes.set(req, { path: url.pathname, step,
          primary: data.project_id === process.env.STUDIO_PRIMARY_PROJECT });
      } catch { /* unsupported payload */ }
    });
    tab.on("response", (res) => {
      const write = writes.get(res.request());
      if (write && write.step === step) receipts.push({ ...write, status: res.status() });
    });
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

const selector = 'a[href],button,select,input,textarea,summary,[role="button"],[role="link"],[role="checkbox"],[role="tab"],[role="menuitem"]';
function observe({ selector, marker }) {
  const clip = (s, n = 90) => (s || "").replace(/\s+/g, " ").trim().slice(0, n);
  const shown = (el) => el.getClientRects().length && getComputedStyle(el).visibility === "visible"
    && !el.closest('[hidden],[inert],[aria-hidden="true"],[data-sensitive]');
  const visible = (q) => [...document.querySelectorAll(q)].filter(shown);
  const modal = visible('dialog[open],[role="dialog"],[role="alertdialog"]').at(-1);
  const forms = [...document.forms];
  const controls = [];
  const all = [...document.querySelectorAll(selector)];
  for (const [index, el] of all.entries()) {
    if (!shown(el) || (modal && !modal.contains(el)) || controls.length >= 80) continue;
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
    const form = forms.indexOf(el.form);
    const item = { index, role, name, type, form, disabled: el.matches(':disabled,[aria-disabled="true"]') || !!el.readOnly,
      context: clip(el.closest("tr")?.innerText || el.closest("fieldset")?.querySelector("legend")?.innerText
        || el.form?.getAttribute("aria-label") || el.closest("nav")?.getAttribute("aria-label"), 60) };
    if (el.form?.hasAttribute("action")) {
      const dest = new URL(el.form.action);
      if (dest.origin === location.origin) item.endpoint = dest.pathname;
    }
    if (el.matches("a")) {
      const dest = new URL(el.href, location.href);
      if (dest.origin !== location.origin || dest.username || dest.password || dest.pathname.startsWith("/api/")
        || dest.search || el.download || el.target === "_blank") continue;
      item.to = dest.pathname + dest.hash;
    }
    if (el.matches("input,textarea,select")) {
      Object.assign(item, { required: !!el.required, invalid: !el.validity.valid || el.getAttribute("aria-invalid") === "true",
        filled: !!el.value, synthetic: !!marker && el.value === marker,
        min: el.min || "", max: el.max || "", limit: el.maxLength, minimum: el.minLength });
    }
    if (role === "checkbox" || role === "radio") item.checked = el.checked ?? (el.getAttribute("aria-checked") === "true");
    if (el.matches("select")) {
      item.selected = el.selectedIndex;
      item.options = [...el.options].slice(0, 20).flatMap((o, i) => o.disabled || !o.value ? [] : [{ i, label: clip(o.label, 45) }]);
    }
    controls.push(item);
  }
  return { path: location.pathname + location.hash, heading: clip(modal?.getAttribute("aria-label") ||
      (modal || document).querySelector("h1,h2,h3")?.innerText || document.title),
    modal: !!modal, controls, rows: visible("tbody tr").length, text: clip(document.body.innerText, 800),
    messages: visible('[role="alert"],[role="status"],[aria-live="polite"]').map((n) => clip(n.innerText, 160)).filter(Boolean).slice(-5) };
}

const capture = (marker) => page.evaluate(observe, { selector, marker });
async function act(c) {
  if (c.tool === "switch") return switchTo(c.actor, c.entry);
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
  const fresh = await capture(c.marker);
  const current = fresh.controls.find((el) => el.index === c.index);
  if (!item || !current || current.disabled || JSON.stringify(current) !== JSON.stringify(item)
    || state.path !== fresh.path || state.modal !== fresh.modal) throw new Error("stale");
  const accessible = page.getByRole(item.role, { name: item.name, exact: true });
  const indexed = page.locator(selector).nth(item.index);
  const locator = await accessible.count() === 1 && await accessible.and(indexed).count() === 1 ? accessible : indexed;
  const handle = await locator.elementHandle({ timeout: 800 });
  if (!handle || !(await handle.isVisible()) || !(await handle.isEnabled())) throw new Error("stale");
  if (c.tool === "submit" && item.endpoint) {
    // Arm the wait before clicking. A previously idle page can schedule the write after
    // another request. Return only an explicit boolean acknowledgement, never the body.
    outcome = page.waitForResponse((res) => {
      const url = new URL(res.url());
      return url.origin === origin && url.pathname === item.endpoint
        && ["POST", "PUT", "PATCH"].includes(res.request().method());
    }, { timeout: 5000 }).then(async (res) => {
      const body = await res.json();
      return body?.accepted === true || body?.saved === true || body?.success === true;
    }).catch(() => false);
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
  marker = command.marker;
  receipts = [];
  outcome = null;
  dialog = null;
  let error = "", status = null, field = null, scope = null;
  try {
    const result = await act(command);
    if (typeof result === "number") status = result;
    if (result?.scope) scope = { ...result.scope, visible: result.visible };
    if (result?.field) field = result.field;
  } catch {
    if (!page || page.isClosed() || !browser.isConnected() || command.tool === "switch") throw new Error("browser lost");
    error = "Action unavailable or stale. Inspect the new page.";
  }
  const validation = command.tool === "submit" && await page.evaluate(() => window.__ftInvalid > 0);
  const accepted = !!outcome && !validation && !error
    && await Promise.race([outcome, page.waitForTimeout(5500).then(() => false)]);
  await page.waitForLoadState("domcontentloaded", { timeout: 2000 }).catch(() => {});
  await page.waitForLoadState("networkidle", { timeout: 1500 }).catch(() => {});
  await page.waitForTimeout(160);
  if (new URL(page.url()).origin !== origin) throw new Error("outside target");
  state = await capture(command.marker);
  const matches = field && await field.evaluate((input, value) => input.isConnected && input.value === value,
    command.value).catch(() => false);
  await inspect.snapshot(actor, page);
  await inspect.flush();
  const screenshot = "observation-" + step + ".png";
  await page.screenshot({ path: path.join(folder, screenshot), animations: "disabled",
    mask: [page.locator('input[type="password"],[data-sensitive],input[autocomplete="one-time-code"]')] });
  emit({ event: "observed", ...state, actor, screenshot, error, status, dialog, receipts, matches, validation, scope, accepted });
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
