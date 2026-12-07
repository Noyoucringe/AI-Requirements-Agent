// Driven by pytest against a disposable MongoDB database and a synthetic HTTP provider.
import assert from "node:assert/strict";
import path from "node:path";
import { chromium } from "@playwright/test";

const [url, fixtureDir] = process.argv.slice(2);
const browser = await chromium.launch({
  channel: process.env.STUDIO_BROWSER_CHANNEL || "msedge",
  args: [
    "--use-fake-ui-for-media-stream",
    "--use-fake-device-for-media-stream",
    "--use-file-for-fake-audio-capture=" + path.join(fixtureDir, "library.wav"),
  ],
});
try {
  const context = await browser.newContext({
    permissions: ["microphone"],
    viewport: { width: 1240, height: 900 },
  });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const project=(await (await context.request.post(url+"/api/catalog/projects",{data:{name:"Browser project"}})).json()).project_id;
  const feature=(await (await context.request.post(url+"/api/catalog/features",{data:{name:"Lending",project_id:project}})).json()).feature_id;
  const release=(await (await context.request.post(url+"/api/catalog/releases",{data:{name:"v1",project_id:project}})).json()).release_id;
  await page.goto(url);
  await page.getByRole("heading", { name: "Generate requirements" }).waitFor();
  await page.getByRole("button", { name: "Switch to light theme" }).click();
  await page.reload();
  await page.getByRole("button", { name: "Switch to dark theme" }).click();
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await page.getByRole("button", { name: "Save and test connection" }).click();
  await page.getByText("Provider connection verified.").waitFor();
  await page.getByRole("button", { name: "Close settings" }).click();
  await page.getByLabel("Select Project").selectOption(project);
  await page.getByLabel("Select Feature").selectOption(feature);
  await page.getByLabel("Select Release").selectOption(release);
  for (const [type, file] of [
    ["Word", "library.docx"],
    ["Excel", "library.xlsx"],
    ["Audio", "library.wav"],
    ["Video", "library.mp4"],
  ]) {
    await page.getByRole("button", { name: type, exact: true }).click();
    await page
      .locator("input[type=file]")
      .setInputFiles(path.join(fixtureDir, file));
  }
  await page.getByRole("button", { name: "Text", exact: true }).click();
  await page.getByLabel("Text input").fill("Members must renew books online.");
  await page.getByRole("button", { name: "Voice", exact: true }).click();
  await page.getByRole("button", { name: "Start recording" }).click();
  await page.getByText(/Recording · 0:06/).waitFor();
  await page.getByRole("button", { name: "Stop recording" }).click();
  await page.locator("audio[controls]").waitFor();
  await page
    .getByRole("button", { name: "Generate Requirements", exact: true })
    .click();
  await page
    .getByRole("button", { name: "Open review" })
    .click({ timeout: 180000 });
  await page
    .getByRole("heading", { name: "Renew borrowed books", exact: true })
    .waitFor();
  await page.getByRole("button", { name: "Reject", exact: true }).click();
  await page.locator(".detail .tag.rejected").waitFor();
  await page.getByRole("button", { name: "Rewrite", exact: true }).click();
  await page
    .getByLabel("AI rewrite instructions")
    .fill("Clarify active loans.");
  await page.getByRole("button", { name: "Propose rewrite" }).click();
  await page.waitForFunction(() =>
    document.querySelector('input[value="Online loan renewal"]'),
  );
  await page.getByLabel("Proposed title").fill("Library loan renewal");
  await page.getByRole("button", { name: "Confirm revision" }).click();
  await page.getByRole("heading", { name: "Library loan renewal" }).waitFor();
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.locator(".detail .tag.approved").waitFor();
  await page.reload();
  await page
    .getByRole("button", { name: "Approved requirements", exact: true })
    .click();
  await page.getByLabel("Search requirements").fill("Library");
  await page.getByLabel("Category filter").selectOption("Functional");
  await page.getByRole("button", { name: "History", exact: true }).click();
  await page.getByText(/v2 · approved/).waitFor();
  assert.equal(await page.locator(".record-list button").count(), 1);
  await page.setViewportSize({ width: 375, height: 812 });
  await page.getByRole("button", { name: "Generate", exact: true }).click();
  assert.equal(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
    true,
  );
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
