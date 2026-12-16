import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { setCsrf } from "./api";
import { PortfolioBoard } from "./admin/PortfolioBoard";

afterEach(() => {
  cleanup();
  setCsrf(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

type P = { project_id: string; name: string; portfolio_id: string | null; lifecycle_status: string; permissions: string[] };
const proj = (id: string, name: string, portfolio: string | null, permissions = ["projects.read", "projects.update"]): P => ({
  project_id: id, name, portfolio_id: portfolio, lifecycle_status: "active", permissions,
});

const structure = (over = {}) => ({
  organization: { organization_id: "ORG", name: "Org" },
  clients: [{ client_id: "CL-1", name: "Acme" }],
  business_units: [{ business_unit_id: "BU-1", name: "Retail" }],
  portfolios: [
    { portfolio_id: "PF-A", name: "Portfolio A", status: "active", owner_name: "Olive", project_count: 1 },
    { portfolio_id: "PF-B", name: "Portfolio B", status: "setup", owner_name: null, project_count: 0 },
  ],
  can: { manage_structure: true, create_portfolio: true },
  ...over,
});

const preview = (over = {}) => ({
  from: null, to: { portfolio_id: "PF-B", name: "Portfolio B" }, changed: true,
  access_ends: { count: 0, people: [] }, access_begins: { count: 1, people: [{ name: "Bea", role_id: "portfolio_owner" }] }, ...over,
});

function serve(opts: { projects?: P[]; structure?: object; preview?: object; move?: () => Response }) {
  const state = { projects: opts.projects ?? [proj("P1", "Edtestz", null), proj("P2", "Edtestz1", "PF-A")] };
  const calls: { url: string; method: string; body?: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const method = init?.method ?? "GET";
      calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
      if (url.includes("/organization/structure")) return Response.json(opts.structure ?? structure());
      if (url.includes("/portfolio-move")) return Response.json(opts.preview ?? preview());
      if (url.endsWith("/portfolio") && method === "POST") {
        const res = opts.move ? opts.move() : Response.json({ project_id: "P1", portfolio_id: "PF-B", previous_portfolio_id: null, changed: true });
        if (res.ok) {
          const body = JSON.parse(String(init!.body));
          const id = url.split("/").slice(-2)[0];
          state.projects = state.projects.map((p) => (p.project_id === id ? { ...p, portfolio_id: body.portfolio_id } : p));
        }
        return res;
      }
      if (url.includes("/organization/portfolios") && method === "POST") return Response.json({ portfolio_id: "PF-NEW" }, { status: 201 });
      if (url.includes("/catalog/projects")) return Response.json(state.projects);
      return Response.json({ detail: "Not found." }, { status: 404 });
    }),
  );
  return calls;
}

const region = (name: string) => screen.getByRole("region", { name });

describe("portfolio board", () => {
  it("shows the unassigned tray and each portfolio with its projects", async () => {
    serve({});
    render(<PortfolioBoard />);
    const tray = await screen.findByRole("region", { name: "Unassigned projects" });
    expect(within(tray).getByText("Edtestz")).toBeTruthy();
    expect(within(region("Projects in Portfolio A")).getByText("Edtestz1")).toBeTruthy();
    expect(within(region("Projects in Portfolio B")).getByText(/No projects in this portfolio/)).toBeTruthy();
  });

  it("says plainly when there are no portfolios or everything is assigned", async () => {
    serve({ structure: structure({ portfolios: [] }), projects: [] });
    render(<PortfolioBoard />);
    expect(await screen.findByText("No portfolios yet")).toBeTruthy();
    expect(screen.getByText("All projects are assigned")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: /New portfolio/ }).length).toBeGreaterThan(0);
  });

  it("offers creation only when the server says the caller may create portfolios", async () => {
    serve({ structure: structure({ can: { manage_structure: false, create_portfolio: false } }) });
    render(<PortfolioBoard />);
    await screen.findByRole("region", { name: "Unassigned projects" });
    expect(screen.queryByRole("button", { name: /New portfolio/ })).toBeNull();
  });

  it("offers dragging and moving only for projects the caller may update", async () => {
    serve({ projects: [proj("P1", "Edtestz", null, ["projects.read"]), proj("P2", "Edtestz1", null)] });
    render(<PortfolioBoard />);
    await screen.findByText("Edtestz");
    expect(screen.queryByRole("button", { name: "Move Edtestz to a portfolio" })).toBeNull();
    expect(screen.getByRole("button", { name: "Move Edtestz1 to a portfolio" })).toBeTruthy();
    expect(screen.getByText("Edtestz").closest("li")!.getAttribute("draggable")).toBe("false");
  });

  it("moves a project by drag and drop after a preview and a confirmation", async () => {
    const calls = serve({});
    render(<PortfolioBoard />);
    const chip = (await screen.findByText("Edtestz")).closest("li")!;
    const data = { setData: vi.fn(), getData: () => "P1", effectAllowed: "" };
    fireEvent.dragStart(chip, { dataTransfer: data });
    fireEvent.dragOver(region("Projects in Portfolio B"), { dataTransfer: data });
    fireEvent.drop(region("Projects in Portfolio B"), { dataTransfer: data });
    // Nothing has moved yet: the dialog states what changes and asks first.
    expect(await screen.findByText(/Access begins for 1 person/)).toBeTruthy();
    expect(screen.getByText(/Bea \(Portfolio owner\)/)).toBeTruthy();
    expect(within(region("Unassigned projects")).getByText("Edtestz")).toBeTruthy();
    expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/portfolio"))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Move project" }));
    await waitFor(() => expect(within(region("Projects in Portfolio B")).getByText("Edtestz")).toBeTruthy());
    expect(screen.getByRole("status").textContent).toContain('"Edtestz" moved to Portfolio B.');
    const post = calls.find((c) => c.method === "POST" && c.url.endsWith("/portfolio"))!;
    expect(post.body).toEqual({ portfolio_id: "PF-B", expected_portfolio_id: null });
  });

  it("moves a project with the keyboard-accessible Move control", async () => {
    const calls = serve({ preview: preview({ from: { portfolio_id: "PF-A", name: "Portfolio A" }, to: null, access_begins: { count: 0, people: [] } }) });
    render(<PortfolioBoard />);
    fireEvent.click(await screen.findByRole("button", { name: "Move Edtestz1 to a portfolio" }));
    const select = await screen.findByRole("combobox", { name: "Move to portfolio" });
    expect((select as HTMLSelectElement).value).toBe("PF-A");
    fireEvent.change(select, { target: { value: "" } });
    expect(await screen.findByText(/No one's portfolio-level access/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Move project" }));
    await waitFor(() => expect(within(region("Unassigned projects")).getByText("Edtestz1")).toBeTruthy());
    expect(calls.find((c) => c.method === "POST" && c.url.endsWith("/portfolio"))!.body).toEqual({ portfolio_id: null, expected_portfolio_id: "PF-A" });
  });

  it("keeps the project where it was and shows the server's refusal", async () => {
    serve({ move: () => Response.json({ detail: "You do not have permission to create projects there." }, { status: 403 }) });
    render(<PortfolioBoard />);
    fireEvent.click(await screen.findByRole("button", { name: "Move Edtestz to a portfolio" }));
    fireEvent.change(await screen.findByRole("combobox", { name: "Move to portfolio" }), { target: { value: "PF-B" } });
    await screen.findByText(/Access begins/);
    fireEvent.click(screen.getByRole("button", { name: "Move project" }));
    expect((await screen.findByRole("alert")).textContent).toContain("You do not have permission to create projects there.");
    expect(within(region("Unassigned projects")).getByText("Edtestz")).toBeTruthy();
    expect(within(region("Projects in Portfolio B")).queryByText("Edtestz")).toBeNull();
  });

  it("shows a refused preview instead of hiding it", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) =>
        url.includes("/organization/structure")
          ? Response.json(structure())
          : url.includes("/portfolio-move")
            ? Response.json({ detail: "Select a valid portfolio." }, { status: 422 })
            : Response.json([proj("P1", "Edtestz", null)]),
      ),
    );
    render(<PortfolioBoard />);
    fireEvent.click(await screen.findByRole("button", { name: "Move Edtestz to a portfolio" }));
    fireEvent.change(await screen.findByRole("combobox", { name: "Move to portfolio" }), { target: { value: "PF-B" } });
    expect((await screen.findByRole("alert")).textContent).toContain("Select a valid portfolio.");
    expect((screen.getByRole("button", { name: "Move project" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("creates a portfolio with an optional owner", async () => {
    const calls = serve({});
    render(<PortfolioBoard />);
    fireEvent.click((await screen.findAllByRole("button", { name: /New portfolio/ }))[0]);
    const create = screen.getByRole("button", { name: "Create portfolio" }) as HTMLButtonElement;
    expect(create.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Portfolio name"), { target: { value: "Fresh" } });
    fireEvent.change(screen.getByLabelText("Customer (optional)"), { target: { value: "CL-1" } });
    fireEvent.change(screen.getByLabelText("Owner name (optional)"), { target: { value: "Olga" } });
    expect(screen.getByText(/both a name and an email/)).toBeTruthy();
    expect(create.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Owner email (optional)"), { target: { value: "olga@example.test" } });
    fireEvent.click(create);
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain('Portfolio "Fresh" created with Olga as owner.'));
    const [made, owner] = calls.filter((c) => c.method === "POST");
    expect(made.body).toEqual({ name: "Fresh", description: "", client_id: "CL-1", business_unit_id: null });
    expect(owner.url).toContain("/portfolios/PF-NEW/owner");
  });

  it("reports a failed owner step honestly: the portfolio exists, the owner does not", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url.includes("/organization/structure")) return Response.json(structure());
        if (url.endsWith("/owner")) return Response.json({ detail: "That person cannot be invited." }, { status: 409 });
        if (url.includes("/organization/portfolios") && init?.method === "POST") return Response.json({ portfolio_id: "PF-NEW" }, { status: 201 });
        return Response.json([]);
      }),
    );
    render(<PortfolioBoard />);
    fireEvent.click((await screen.findAllByRole("button", { name: /New portfolio/ }))[0]);
    fireEvent.change(screen.getByLabelText("Portfolio name"), { target: { value: "Fresh" } });
    fireEvent.change(screen.getByLabelText("Owner name (optional)"), { target: { value: "Olga" } });
    fireEvent.change(screen.getByLabelText("Owner email (optional)"), { target: { value: "olga@example.test" } });
    fireEvent.click(screen.getByRole("button", { name: "Create portfolio" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain('Portfolio "Fresh" was created, but the owner could not be assigned');
    expect(alert.textContent).toContain("That person cannot be invited.");
  });
});
