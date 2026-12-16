// What the browser's developer tools would show during a run, through the Chrome DevTools Protocol:
// the application's requests with their status and timing, console errors, uncaught exceptions and
// an outline of the screen. No header, request body, cookie or field value is ever read.
const KEPT_OK = 600; // successful requests; failures are always reported
const KEPT_ALL = 1500;

/** The screen's structure and the words a person would act on. Runs in the page. */
function outline() {
  // innerText, not textContent: it keeps a button's icon letter, label and note apart.
  const clip = (text) => (text || "").trim().replace(/\s+/g, " ").slice(0, 120);
  const shown = (node) => node.getClientRects().length > 0 && getComputedStyle(node).visibility !== "hidden";
  const all = (selector, map, most = 30) => [...document.querySelectorAll(selector)].filter(shown).slice(0, most).map(map);
  const label = (node) => clip(node.getAttribute("aria-label") || node.labels?.[0]?.firstChild?.textContent || node.getAttribute("placeholder"));
  return {
    path: location.pathname + location.hash,
    title: clip(document.title),
    headings: all("h1, h2, h3", (n) => `${n.tagName.toLowerCase()} ${clip(n.innerText)}`, 20),
    dialogs: all('[role="dialog"], [role="alertdialog"]', (n) => clip(n.getAttribute("aria-label") || n.querySelector("h2, h3")?.innerText), 5),
    messages: all('[role="alert"], [role="status"]', (n) => clip(n.innerText), 10).filter(Boolean),
    buttons: all("button", (n) => ({ name: clip(n.getAttribute("aria-label") || n.innerText), disabled: n.disabled })),
    // Whether a field is filled, never with what.
    fields: all("input, select, textarea", (n) => ({ label: label(n), type: n.type, disabled: n.disabled,
      required: n.required, invalid: n.getAttribute("aria-invalid") === "true", filled: !!n.value })),
    rows: document.querySelectorAll("tbody tr").length,
  };
}

export function diagnostics({ emit, origin, step, slowMs = 3000 }) {
  let total = 0;
  let succeeded = 0;
  const open = new Set(); // every participant's requests that have no outcome yet
  const settling = new Set(); // outcomes still being written
  const send = (kind, actor, detail, stepId = step()) => {
    if (total >= KEPT_ALL) return;
    total += 1;
    emit({ event: "diagnostic", kind, actor, step_id: stepId, at: new Date().toISOString(), ...detail });
  };
  const local = (address) => {
    try {
      const url = new URL(address);
      return url.origin === origin ? url.pathname : null; // never the query string
    } catch {
      return null;
    }
  };
  const trim = (text) => String(text || "").replaceAll(origin, "").slice(0, 600);
  // Raised by a script from somewhere else, such as other software injecting one: not the application's.
  const foreign = (address) => /^https?:/.test(address || "") && local(address) === null;

  return {
    async attach(context, actor, page) {
      const cdp = await context.newCDPSession(page);
      const pending = new Map();
      cdp.on("Network.requestWillBeSent", ({ requestId, request, type, timestamp }) => {
        const path = local(request.url);
        if (path === null) return;
        open.delete(pending.get(requestId)); // a redirect goes on under the same id
        const found = { actor, started: timestamp, at: Date.now(), step: step(), sent: { method: request.method, path, type, status: 0 } };
        pending.set(requestId, found);
        open.add(found);
      });
      cdp.on("Network.responseReceived", ({ requestId, response }) => {
        const found = pending.get(requestId);
        if (!found) return;
        found.sent.status = response.status;
        if (response.timing) found.sent.waited_ms = Math.round(response.timing.receiveHeadersEnd);
      });
      const finish = async (requestId, timestamp, error) => {
        const found = pending.get(requestId);
        if (!found) return;
        pending.delete(requestId);
        open.delete(found);
        const request = found.sent;
        request.duration_ms = Math.round((timestamp - found.started) * 1000);
        if (error) request.error = error;
        if (!error && request.status < 400 && ++succeeded > KEPT_OK) return;
        if (request.status >= 400) {
          // The application's own one-line explanation, when there is one.
          const answer = await cdp.send("Network.getResponseBody", { requestId }).catch(() => null);
          try {
            const { detail } = JSON.parse(answer.body);
            if (typeof detail === "string") request.detail = detail.slice(0, 300);
          } catch { /* not JSON */ }
        }
        send("network", actor, request, found.step);
      };
      const settle = (...args) => {
        const work = finish(...args).catch(() => undefined);
        settling.add(work);
        void work.finally(() => settling.delete(work));
      };
      cdp.on("Network.loadingFinished", ({ requestId, timestamp }) => settle(requestId, timestamp));
      cdp.on("Network.loadingFailed", ({ requestId, timestamp, errorText, canceled }) =>
        settle(requestId, timestamp, canceled ? "cancelled" : errorText));
      cdp.on("Runtime.consoleAPICalled", ({ type, args, stackTrace }) => {
        if (!["error", "warning", "assert"].includes(type) || foreign(stackTrace?.callFrames?.[0]?.url)) return;
        send("console", actor, { level: type === "warning" ? "warning" : "error",
          message: trim(args.map((a) => a.value ?? a.description ?? "").join(" ")) });
      });
      cdp.on("Runtime.exceptionThrown", ({ exceptionDetails: e }) => {
        if (foreign(e.url || e.stackTrace?.callFrames?.[0]?.url)) return;
        send("exception", actor, { level: "error", message: trim((e.exception?.description || e.text).split("\n").slice(0, 5).join("\n")) });
      });
      // Browser-reported problems, such as a blocked script. Network ones are already covered above.
      cdp.on("Log.entryAdded", ({ entry }) => {
        if (entry.level === "error" && entry.source !== "network" && !foreign(entry.url))
          send("console", actor, { level: "error", message: trim(entry.text) });
      });
      await Promise.all([cdp.send("Network.enable"), cdp.send("Runtime.enable"), cdp.send("Log.enable")]);
    },

    /** Waits for what is still being written; after a failure, also reports requests still unfinished. */
    async flush(failed = false) {
      await Promise.all(settling);
      if (!failed) return;
      for (const found of open) {
        const waited = Date.now() - found.at;
        if (waited < slowMs || found.sent.type === "EventSource") continue;
        open.delete(found);
        send("network", found.actor, { ...found.sent, duration_ms: waited, error: "unfinished", unanswered: true }, found.step);
      }
    },

    /** The screen as it is now, for the given step. */
    async snapshot(actor, page) {
      if (page.url() === "about:blank") return;
      const dom = await page.evaluate(outline).catch(() => null);
      if (dom) send("dom", actor, dom);
    },
  };
}
