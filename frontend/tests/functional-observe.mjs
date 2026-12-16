// The watching layer on its own, in real Edge against a page served here: what it reports and draws
// comes from the actions actually performed, secrets never leave the page, participants stay apart.
// Run with a folder for the frames as its argument; started by backend/tests/test_functional_visual.py.
import assert from "node:assert/strict";
import { mkdirSync, readFileSync } from "node:fs";
import { createServer } from "node:http";
import path from "node:path";
import { chromium, expect } from "@playwright/test";
import { observer } from "./functional/observe.mjs";

const folder = process.argv[2];
mkdirSync(path.join(folder, "preview"), { recursive: true });
const SECRET = "Sup3r-Secret-Value";
const TYPED = "Quarterly figures";

const server = createServer((_request, response) => {
  response.setHeader("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'");
  response.setHeader("Content-Type", "text/html");
  response.end(`<!doctype html><title>t</title><body><h1>Sign in</h1>
    <label>Name <input id="name"></label><br><label>Password <input id="password" type="password"></label><br>
    <label>Project <select id="project"><option>One</option><option>Two</option></select></label><br>
    <button id="go">Continue</button>${"<br>".repeat(120)}<button id="far">Far down</button>`);
});
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const url = `http://127.0.0.1:${server.address().port}/`;

const browser = await chromium.launch({ channel: process.env.STUDIO_BROWSER_CHANNEL || "msedge" });
const events = [];
// "visible" also draws inside the page; the browser itself stays headless here.
const watch = observer({ mode: "visible", folder, emit: (e) => events.push(e) });
const open = async (actor) => {
  const context = await browser.newContext({ viewport: { width: 1000, height: 700 } });
  await watch.prepare(context, actor);
  const page = await context.newPage();
  await watch.attach(context, actor, page);
  await page.goto(url);
  return page;
};
const actions = (actor, action) => events.filter((e) => e.event === "action" && e.actor === actor && e.action === action);
const inside = ([x, y], [left, top, width, height]) => x >= left && x <= left + width && y >= top && y <= top + height;

try {
  const alice = await open("alice");
  const bob = await open("bob");

  watch.activate("alice");
  await alice.getByLabel("Name").fill(TYPED);
  await alice.getByLabel("Password").fill(SECRET);
  await alice.getByLabel("Project").selectOption("Two");
  await alice.getByRole("button", { name: "Continue" }).click();
  await expect.poll(() => actions("alice", "click").length).toBeGreaterThan(0);

  // The reported click is where the browser's mouse really was, inside the button that was clicked.
  const click = actions("alice", "click").at(-1);
  const button = await alice.getByRole("button", { name: "Continue" }).boundingBox();
  assert.equal(click.element, 'button "Continue"');
  assert.ok(inside(click.cursor, [button.x - 1, button.y - 1, button.width + 2, button.height + 2]), JSON.stringify([click, button]));
  assert.deepEqual(click.viewport, [1000, 700]);
  // The drawn cursor and highlight follow that click.
  const drawn = await alice.locator("[data-ft-overlay]").first().evaluate((n) => [parseFloat(n.style.left), parseFloat(n.style.top)]);
  assert.deepEqual(drawn, click.cursor);

  // Typing shows how much, never what; a secret shows nothing at all.
  const typing = actions("alice", "type");
  assert.ok(typing.some((e) => e.characters === TYPED.length), JSON.stringify(typing));
  const secret = typing.filter((e) => e.element === "password or secret field");
  assert.ok(secret.length && secret.every((e) => !("characters" in e)), JSON.stringify(typing));
  assert.ok(!JSON.stringify(events).includes(SECRET) && !JSON.stringify(events).includes(TYPED));
  const style = await alice.locator("#password").evaluate((n) => [getComputedStyle(n).color, getComputedStyle(n).webkitTextSecurity]);
  assert.deepEqual(style, ["rgba(0, 0, 0, 0)", "disc"]);

  // A click far down the page is reported where it happened after scrolling there.
  await alice.getByRole("button", { name: "Far down" }).click();
  await expect.poll(() => actions("alice", "click").at(-1).element).toBe('button "Far down"');
  const far = actions("alice", "click").at(-1);
  assert.ok(far.cursor[1] >= 0 && far.cursor[1] <= 700 && inside(far.cursor, far.box), JSON.stringify(far));
  await expect.poll(() => actions("alice", "scroll").length).toBeGreaterThan(0);

  // Real frames of the participant who is acting.
  const frames = (actor) => events.filter((e) => e.event === "frame" && e.actor === actor);
  await expect.poll(() => frames("alice").length, { timeout: 15000 }).toBeGreaterThan(0);
  const picture = () => readFileSync(path.join(folder, "preview", "frame.jpg"));
  const first = picture();
  assert.deepEqual([...first.subarray(0, 2)], [0xff, 0xd8], "a JPEG");
  assert.deepEqual(frames("alice").at(-1).actors, ["alice", "bob"]);

  // Bob is a separate person: none of Alice's cookies or typing, and their own actions and frames.
  await alice.evaluate(() => { document.cookie = "who=alice"; });
  assert.equal(await bob.evaluate(() => document.cookie), "");
  assert.equal(await bob.getByLabel("Name").inputValue(), "");
  assert.equal(actions("bob", "click").length, 0);
  watch.activate("bob");
  await bob.getByLabel("Name").fill("Bob");
  await expect.poll(() => frames("bob").length, { timeout: 15000 }).toBeGreaterThan(0);
  assert.ok(!picture().equals(first), "the picture changed with the participant");

  // Nothing more is produced once watching stops.
  watch.stop();
  const count = events.filter((e) => e.event === "frame").length;
  await bob.getByLabel("Name").fill("Robert");
  await new Promise((resolve) => setTimeout(resolve, 1500));
  assert.equal(events.filter((e) => e.event === "frame").length, count);
  process.stdout.write("ok\n");
} finally {
  watch.stop();
  await browser.close();
  server.close();
}
