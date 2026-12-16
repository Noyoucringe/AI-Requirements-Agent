// Portfolio creation and project reassignment, through the portfolio board.
import { api, assert, expect, go, join, navigation, note, projectNames, run, shot, signIn, step } from "./harness.mjs";

await run(async () => {
  const admin = await join("super_user");
  const owner = await join("portfolio_owner");
  const analyst = await join("business_analyst");
  const region = (name) => admin.getByRole("region", { name, exact: true });
  const moveDialog = admin.getByRole("alertdialog");

  await step("super_user_opens_board", "The Super User opens the portfolio board", "super_user", async () => {
    await signIn(admin, "su@example.test");
    await go(admin, "Portfolio board");
    await expect(region("Projects in Library Systems")).toContainText("Library Catalogue");
    await expect(region("Projects in Library Systems")).toContainText("Member Loans");
    await shot("super_user", "board");
  });

  await step("owner_reaches_both_projects", "The portfolio owner reaches both projects", "portfolio_owner", async () => {
    await signIn(owner, "portfolio_owner@example.test");
    assert.deepEqual(await projectNames(owner), ["Library Catalogue", "Member Loans"]);
    note("Through the portfolio: Library Catalogue and Member Loans.");
    await shot("portfolio_owner", "both-projects");
  });

  await step("super_user_creates_portfolio", "The Super User creates a portfolio", "super_user", async () => {
    await admin.getByRole("button", { name: "New portfolio" }).click();
    const dialog = admin.getByRole("alertdialog", { name: "New portfolio" });
    await dialog.getByLabel("Portfolio name").fill("Payments Services");
    await dialog.getByRole("button", { name: "Create portfolio" }).click();
    await expect(admin.getByRole("status")).toContainText('Portfolio "Payments Services" created.');
    await expect(region("Projects in Payments Services")).toContainText("No projects in this portfolio");
    await shot("super_user", "created");
  });

  // A reload returns to the home page, so the board is opened again from the server's records.
  const reopenBoard = async () => {
    await admin.reload();
    await go(admin, "Portfolio board");
  };

  const chooseDestination = async () => {
    await admin.getByRole("button", { name: "Move Member Loans to a portfolio" }).click();
    await moveDialog.getByLabel("Move to portfolio").selectOption({ label: "Payments Services" });
    await expect(moveDialog).toContainText("From Library Systems to Payments Services");
  };

  await step("move_is_previewed_and_can_be_cancelled", "A move is previewed and cancelling changes nothing", "super_user", async () => {
    await chooseDestination();
    await expect(moveDialog).toContainText("Access ends for 1 person through the portfolio");
    await shot("super_user", "preview");
    await moveDialog.getByRole("button", { name: "Cancel", exact: true }).click();
    await moveDialog.waitFor({ state: "hidden" });
    await reopenBoard();
    await expect(region("Projects in Library Systems")).toContainText("Member Loans");
    note("Cancelled: after a reload Member Loans is still in Library Systems.");
  });

  await step("project_is_reassigned", "Confirming moves the project, and a reload keeps it there", "super_user", async () => {
    await chooseDestination();
    await moveDialog.getByRole("button", { name: "Move project" }).click();
    await expect(admin.getByRole("status")).toContainText('"Member Loans" moved to Payments Services.');
    await reopenBoard();
    await expect(region("Projects in Payments Services")).toContainText("Member Loans");
    await expect(region("Projects in Library Systems")).not.toContainText("Member Loans");
    await expect(region("Projects in Library Systems")).toContainText("Library Catalogue");
    await shot("super_user", "moved");
  });

  await step("owner_access_follows_the_project", "The old portfolio's owner loses the project", "portfolio_owner", async () => {
    await owner.reload();
    await navigation(owner).waitFor();
    assert.deepEqual(await projectNames(owner), ["Library Catalogue"]);
    note("Member Loans left the owner's portfolio and is no longer readable.");
    await shot("portfolio_owner", "one-project");
  });

  await step("analyst_cannot_manage_portfolios", "A Business Analyst can neither create nor move", "business_analyst", async () => {
    await signIn(analyst, "business_analyst@example.test");
    assert.equal(await navigation(analyst).getByRole("button", { name: "Portfolio board", exact: true }).count(), 0);
    const created = await api(analyst, "POST", "/organization/portfolios", { name: "Not allowed", description: "" });
    assert.equal(created.status, 403, `creating answered ${created.status}`);
    const project = (await api(analyst, "GET", "/catalog/projects")).body[0];
    const moved = await api(analyst, "POST", `/catalog/projects/${project.project_id}/portfolio`,
      { portfolio_id: null, expected_portfolio_id: project.portfolio_id });
    assert.equal(moved.status, 403, `moving answered ${moved.status}`);
    note("Both requests refused with 403.");
    await shot("business_analyst", "no-board");
  });
});
