// What a person watching a run sees: where the browser was clicked and typed in, taken from the
// real input events in the page under test, and frames from the browser's own screencast. It adds
// no waiting and no assertion, and never reads a field's value.
import { renameSync, writeFileSync } from "node:fs";
import path from "node:path";

const SECRET = 'input[type="password"], input[autocomplete*="password"], input[autocomplete="one-time-code"], '
  + 'input[name*="token" i], input[name*="secret" i], input[name*="api_key" i], [data-sensitive]';

/** Runs inside every page of a context, before the application's own code. */
function inPage({ secret, draw }) {
  if (window.top !== window) return;
  // Secret fields are blanked on screen before any screenshot, frame or trace can see them.
  const mask = new CSSStyleSheet();
  mask.replaceSync(`${secret} { -webkit-text-security: disc !important; color: transparent !important; `
    + "text-shadow: none !important; background: #b4c1cc !important; }");
  document.adoptedStyleSheets = [...document.adoptedStyleSheets, mask];

  const clip = (text) => (text || "").trim().replace(/\s+/g, " ").slice(0, 60);
  const describe = (node) => {
    const element = node.closest?.("button, a, input, textarea, select, summary, [role]") || node;
    if (element.matches?.(secret)) return "password or secret field";
    const kinds = { BUTTON: "button", A: "link", TEXTAREA: "field", SELECT: "list", SUMMARY: "toggle" };
    const role = element.getAttribute?.("role")
      || (element.tagName === "INPUT" ? (["checkbox", "radio", "file"].includes(element.type) ? element.type : "field") : kinds[element.tagName])
      || "page area";
    const name = clip(element.getAttribute?.("aria-label") || element.labels?.[0]?.firstChild?.textContent
      || (role === "button" || role === "link" || role === "toggle" ? element.textContent : "") || element.getAttribute?.("placeholder"));
    return name ? `${role} "${name}"` : role;
  };
  const boxOf = (node) => {
    const element = node.closest?.("button, a, input, textarea, select, summary, [role]") || node;
    const r = element.getBoundingClientRect?.();
    return r ? [r.x, r.y, r.width, r.height].map(Math.round) : null;
  };

  let pointer = null;
  let cursor = null;
  let outline = null;
  const layer = (style) => {
    const node = document.createElement("div");
    node.setAttribute("aria-hidden", "true");
    node.dataset.ftOverlay = "";
    Object.assign(node.style, { position: "fixed", pointerEvents: "none", zIndex: "2147483647", left: "0", top: "0" }, style);
    document.documentElement.appendChild(node);
    return node;
  };
  const moveCursor = (x, y) => {
    pointer = [x, y];
    if (!draw) return;
    if (!cursor?.isConnected)
      cursor = layer({ width: "18px", height: "18px", margin: "-9px 0 0 -9px", borderRadius: "50%", background: "rgba(255,178,21,.75)",
        border: "2px solid #101e2b", transition: "left .12s, top .12s" });
    cursor.style.left = x + "px";
    cursor.style.top = y + "px";
  };
  const highlight = (box) => {
    if (!draw || !box) return;
    if (!outline?.isConnected) outline = layer({ border: "3px solid #ffb215", borderRadius: "6px", boxSizing: "border-box" });
    Object.assign(outline.style, { left: box[0] - 3 + "px", top: box[1] - 3 + "px", width: box[2] + 6 + "px", height: box[3] + 6 + "px" });
    outline.animate([{ opacity: 1 }, { opacity: 1 }, { opacity: 0 }], { duration: 1200, fill: "forwards" });
  };
  const report = (action, node, extra = {}) => {
    const box = node ? boxOf(node) : null;
    highlight(box);
    window.__ftObserve?.({ action, element: node ? describe(node) : "page", box, viewport: [innerWidth, innerHeight],
      cursor: pointer, path: location.pathname + location.hash, ...extra }).catch(() => undefined);
  };

  addEventListener("mousemove", (e) => moveCursor(Math.round(e.clientX), Math.round(e.clientY)), true);
  addEventListener("mousedown", (e) => {
    const at = [Math.round(e.clientX), Math.round(e.clientY)];
    moveCursor(...at);
    if (draw)
      layer({ width: "36px", height: "36px", margin: "-18px 0 0 -18px", borderRadius: "50%", border: "3px solid #07739a",
        left: at[0] + "px", top: at[1] + "px" })
        .animate([{ transform: "scale(.3)", opacity: 1 }, { transform: "scale(1.4)", opacity: 0 }], { duration: 600, fill: "forwards" });
    report("click", e.target);
  }, true);
  const typed = new WeakMap();
  addEventListener("input", (e) => {
    const field = e.target;
    if (!(field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement) || ["checkbox", "radio"].includes(field.type)) return;
    if (Date.now() - (typed.get(field) || 0) < 300) return;
    typed.set(field, Date.now());
    // Only how much is in the field, never what; nothing at all for a secret one.
    report("type", field, field.matches(secret) ? {} : { characters: field.value.length });
  }, true);
  addEventListener("change", (e) => { if (e.target instanceof HTMLSelectElement) report("select", e.target); }, true);
  addEventListener("keydown", (e) => { if (["Enter", "Escape", "Tab"].includes(e.key)) report("key " + e.key, e.target); }, true);
  let scrolled = 0;
  addEventListener("scroll", () => {
    if (Date.now() - scrolled < 700) return;
    scrolled = Date.now();
    report("scroll", null);
  }, { capture: true, passive: true });
}

/** While someone is watching, take the real mouse to a field before filling it, so it can be followed. */
function followPointer(page) {
  const locator = Object.getPrototypeOf(page.locator("html"));
  if (locator.ftFollowed) return;
  locator.ftFollowed = true;
  for (const name of ["fill", "selectOption"]) {
    const original = locator[name];
    locator[name] = async function (...args) {
      // isVisible answers at once: an element that is not there yet is left to the action's own waiting.
      if (await this.isVisible().catch(() => false)) {
        await this.scrollIntoViewIfNeeded({ timeout: 1000 }).catch(() => undefined);
        const box = await this.boundingBox({ timeout: 1000 }).catch(() => null);
        if (box) await this.page().mouse.move(box.x + box.width / 2, box.y + box.height / 2).catch(() => undefined);
      }
      return original.apply(this, args);
    };
  }
}

export function observer({ mode, folder, emit }) {
  const watching = mode !== "headless";
  const pages = new Map();
  const frames = new Map(); // actor -> latest screencast frame
  let active = null;
  let sequence = 0;
  let written = null;
  let timer = null;

  const write = () => {
    const frame = frames.get(active);
    if (!frame || frame === written) return;
    written = frame;
    const target = path.join(folder, "preview", "frame.jpg");
    try {
      writeFileSync(target + ".part", Buffer.from(frame.data, "base64"));
      renameSync(target + ".part", target);
    } catch {
      return; // being read at this instant: the next tick writes a newer one
    }
    const url = new URL(pages.get(active).url());
    emit({ event: "frame", frame: ++sequence, actor: active, actors: [...pages.keys()], path: url.pathname + url.hash,
      viewport: pages.get(active).viewportSize() });
  };

  return {
    activate(actor) {
      if (!pages.has(actor) || actor === active) return;
      active = actor;
      written = null;
      if (mode === "visible") pages.get(actor).bringToFront().catch(() => undefined);
    },
    /** Call before the context's first page is opened. */
    async prepare(context, actor) {
      await context.exposeBinding("__ftObserve", (_source, detail) => {
        this.activate(actor);
        // The exposed binding is callable by the page. It can report pointer activity only.
        if (!detail || typeof detail.action !== "string") return;
        const { action, element, box, viewport, cursor, path, characters } = detail;
        const event = { event: "action", actor, action, element, box, viewport, cursor, path };
        if (element !== "password or secret field" && Number.isSafeInteger(characters)) event.characters = characters;
        emit(event);
      });
      await context.addInitScript(inPage, { secret: SECRET, draw: mode === "visible" });
    },
    async attach(context, actor, page) {
      pages.set(actor, page);
      active ??= actor;
      page.on("framenavigated", (frame) => {
        if (frame !== page.mainFrame()) return;
        const url = new URL(frame.url());
        emit({ event: "action", actor, action: "navigate", element: "page", path: url.pathname + url.hash });
      });
      if (!watching) return;
      followPointer(page);
      const session = await context.newCDPSession(page);
      session.on("Page.screencastFrame", ({ data, sessionId }) => {
        frames.set(actor, { data });
        session.send("Page.screencastFrameAck", { sessionId }).catch(() => undefined);
      });
      await session.send("Page.startScreencast", { format: "jpeg", quality: 55, maxWidth: 960, maxHeight: 720, everyNthFrame: 2 });
      // About twice a second at most, and only when the picture changed.
      timer ??= setInterval(write, 600);
    },
    stop() {
      clearInterval(timer);
      timer = null;
    },
  };
}
