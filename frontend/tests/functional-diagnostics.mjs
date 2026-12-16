// The diagnostics layer on its own, in real Edge against a page with deliberate faults: what it
// records comes from the DevTools Protocol, and no query string or field value leaves the page.
// Started by backend/tests/test_functional_diagnostics.py.
import assert from "node:assert/strict";
import { createServer } from "node:http";
import { chromium, expect } from "@playwright/test";
import { diagnostics } from "./functional/diagnostics.mjs";

const SECRET = "Sup3r-Secret-Value";
// Another origin, standing for a script that other software puts into pages.
const elsewhere = createServer((_request, response) => {
  response.setHeader("Content-Type", "text/javascript");
  response.end('console.error("from elsewhere"); setTimeout(() => { throw new Error("not ours"); });');
});
await new Promise((resolve) => elsewhere.listen(0, "127.0.0.1", resolve));
const server = createServer((request, response) => {
  const path = request.url.split("?")[0];
  if (path === "/api/broken") {
    response.writeHead(500, { "Content-Type": "application/json" });
    return response.end('{"detail":"The database is unavailable."}');
  }
  if (path === "/api/forbidden") return response.writeHead(403).end();
  if (path === "/api/hangs") return; // never answered
  if (path === "/app.js") {
    response.setHeader("Content-Type", "text/javascript");
    return response.end(`
      document.getElementById("go").onclick = async () => {
        fetch("/api/hangs");
        await fetch("/api/broken?token=${SECRET}");
        await fetch("/api/forbidden");
        console.warn("deprecated thing");
        console.error("Saving failed");
        setTimeout(() => { throw new TypeError("order is undefined"); });
      };`);
  }
  if (path !== "/") return response.writeHead(404).end();
  response.setHeader("Content-Type", "text/html");
  response.end(`<!doctype html><title>t</title><h1>Orders</h1><label>Password <input type="password" value="${SECRET}"></label>
    <button id="go">Save</button><button><b style="display:block">G</b><span style="display:block">Google</span></button>
    <p role="alert">Could not save.</p><script src="/app.js"></script>
    <script src="http://127.0.0.1:${elsewhere.address().port}/other.js"></script>`);
});
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const origin = `http://127.0.0.1:${server.address().port}`;

const browser = await chromium.launch({ channel: process.env.STUDIO_BROWSER_CHANNEL || "msedge" });
const events = [];
let current = "load";
const inspect = diagnostics({ emit: (e) => events.push(e), origin, step: () => current, slowMs: 300 });
try {
  const context = await browser.newContext();
  const page = await context.newPage();
  await inspect.attach(context, "alice", page);
  await page.goto(origin + "/");
  current = "save";
  await page.getByRole("button", { name: "Save" }).click();
  const of = (kind) => events.filter((e) => e.kind === kind);
  await expect.poll(() => of("exception").length).toBe(1);
  await expect.poll(() => of("network").filter((e) => e.status >= 400 && e.path.startsWith("/api/")).length).toBe(2);
  await page.waitForTimeout(400);
  await inspect.flush(); // a run that goes well says nothing about requests still open
  assert.equal(of("network").filter((e) => e.path === "/api/hangs").length, 0);
  await inspect.flush(true);
  await inspect.snapshot("alice", page);

  const request = (path) => of("network").find((e) => e.path === path);
  const broken = request("/api/broken");
  assert.deepEqual([broken.status, broken.method, broken.step_id, broken.detail], [500, "GET", "save", "The database is unavailable."]);
  assert.ok(broken.duration_ms >= 0 && broken.waited_ms >= 0, JSON.stringify(broken));
  assert.equal(request("/api/forbidden").status, 403);
  const hung = request("/api/hangs");
  assert.deepEqual([hung.unanswered, hung.error, hung.step_id], [true, "unfinished", "save"]);
  assert.ok(hung.duration_ms >= 300);
  assert.equal(request("/").step_id, "load");
  assert.equal(of("exception").length, 1);
  assert.match(of("exception")[0].message, /order is undefined/);
  assert.deepEqual(of("console").map((e) => [e.level, e.message]), [["warning", "deprecated thing"], ["error", "Saving failed"]]);
  const [screen] = of("dom");
  assert.deepEqual(screen.messages, ["Could not save."]);
  assert.deepEqual(screen.buttons, [{ name: "Save", disabled: false }, { name: "G Google", disabled: false }]);
  assert.equal(screen.fields[0].filled, true);
  assert.ok(!JSON.stringify(events).includes(SECRET), "a secret was recorded");
  process.stdout.write("ok\n");
} finally {
  await browser.close();
  server.closeAllConnections();
  server.close();
  elsewhere.close();
}
