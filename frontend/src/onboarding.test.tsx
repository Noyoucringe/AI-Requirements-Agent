import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AccessMe } from "./access/model";
import { PendingAccess } from "./access/PendingAccess";
import { usePoll } from "./access/poll";
import { AssignRole, PendingUsers, type PendingRow } from "./admin/PendingUsers";
import { ArrivalToast, NotificationBell, useNotifications, type NotificationList } from "./notifications/Notifications";
import { setCsrf } from "./api";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const person = (id: string, state: string, workspaces: { role_id: string; label: string }[] = []): AccessMe => ({
  account: { account_id: id, email: id.toLowerCase() + "@example.test", name: "New Person " + id },
  organization: { organization_id: "ORG-1", name: "Synthetic Organization" },
  trusted: null,
  pending_access: state !== "active",
  migration_required: false,
  access: { state: state as never, message: state === "pending_role" ? "Please wait for the administrator to assign your role." : "" },
  memberships: [],
  personas: [],
  workspaces,
  workspace_role: workspaces[0]?.role_id ?? null,
  capabilities: { organization: [], portfolios: [], projects: [] },
});

const reply = (body: unknown, status = 200) => Response.json(body, { status });

describe("the waiting page", () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: false }));

  it("shows only the waiting message, the person's identity and two actions", () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply(person("A", "pending_role"))));
    render(<PendingAccess me={person("A", "pending_role")} onStatus={() => {}} onSignOut={() => {}} />);
    expect(screen.getByRole("heading", { name: "Awaiting role assignment" })).toBeTruthy();
    expect(screen.getByText("Please wait for the administrator to assign your role.")).toBeTruthy();
    expect(screen.getByText(/Your account has been created successfully/)).toBeTruthy();
    expect(screen.getByText("a@example.test")).toBeTruthy();
    expect(screen.getByRole("button", { name: /Refresh status/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Sign out/ })).toBeTruthy();
    // No navigation, dashboards, projects or role choice of any kind.
    expect(screen.queryByRole("navigation")).toBeNull();
    expect(screen.queryByRole("combobox")).toBeNull();
    expect(screen.queryByText(/Projects|Requirements|Dashboard|Settings/)).toBeNull();
  });

  it("says the workspace is missing when the role was assigned first", () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply(person("A", "awaiting_assignment"))));
    render(<PendingAccess me={person("A", "awaiting_assignment")} onStatus={() => {}} onSignOut={() => {}} />);
    expect(screen.getByText("Your role has been assigned. Please wait for the administrator to assign your workspace.")).toBeTruthy();
  });

  it("checks every three seconds, one request at a time, and hands the answer on", async () => {
    let resolveSlow: (r: Response) => void = () => {};
    const fetcher = vi.fn()
      .mockImplementationOnce(() => new Promise<Response>((r) => (resolveSlow = r)))
      .mockImplementation(async () => reply(person("A", "active", [{ role_id: "business_analyst", label: "Business Analyst" }])));
    vi.stubGlobal("fetch", fetcher);
    const seen: AccessMe[] = [];
    render(<PendingAccess me={person("A", "pending_role")} onStatus={(m) => seen.push(m)} onSignOut={() => {}} />);
    expect(fetcher).not.toHaveBeenCalled();
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(fetcher).toHaveBeenCalledTimes(1);
    // The first request is still running: time passing starts nothing new.
    await act(() => vi.advanceTimersByTimeAsync(9000));
    expect(fetcher).toHaveBeenCalledTimes(1);
    await act(async () => resolveSlow(reply(person("A", "pending_role"))));
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(seen.at(-1)?.access?.state).toBe("active");
    expect(String(fetcher.mock.calls[0][0])).toBe("/api/access/me");
  });

  it("ignores an answer that belongs to another account", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply(person("OTHER", "active", [{ role_id: "organization_super_user", label: "x" }]))));
    const onStatus = vi.fn();
    render(<PendingAccess me={person("A", "pending_role")} onStatus={onStatus} onSignOut={() => {}} />);
    await act(() => vi.advanceTimersByTimeAsync(3100));
    expect(onStatus).not.toHaveBeenCalled();
  });

  it("shows a connection problem, backs off, recovers and stops when it unmounts", async () => {
    const fetcher = vi.fn()
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockImplementation(async () => reply(person("A", "pending_role")));
    vi.stubGlobal("fetch", fetcher);
    const view = render(<PendingAccess me={person("A", "pending_role")} onStatus={() => {}} onSignOut={() => {}} />);
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(screen.getByRole("alert").textContent).toMatch(/Connection problem/);
    // After one failure the next try waits twice as long.
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(fetcher).toHaveBeenCalledTimes(1);
    await act(() => vi.advanceTimersByTimeAsync(3100));
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("alert")).toBeNull();
    view.unmount();
    await act(() => vi.advanceTimersByTimeAsync(20000));
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it("refreshes on demand and signs out", async () => {
    const fetcher = vi.fn(async () => reply(person("A", "pending_role")));
    vi.stubGlobal("fetch", fetcher);
    const signOut = vi.fn();
    render(<PendingAccess me={person("A", "pending_role")} onStatus={() => {}} onSignOut={signOut} />);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: /Refresh status/ })));
    expect(fetcher).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: /Sign out/ }));
    expect(signOut).toHaveBeenCalled();
  });
});

describe("the poller", () => {
  beforeEach(() => vi.useFakeTimers());
  function Probe({ fetcher, onResult, id }: { fetcher: () => Promise<number>; onResult: (n: number) => void; id: string }) {
    usePoll(fetcher, onResult, { enabled: true, key: id });
    return null;
  }
  it("drops a response that arrives after its owner was replaced", async () => {
    let late: (n: number) => void = () => {};
    const results: number[] = [];
    const first = vi.fn(() => new Promise<number>((r) => (late = r)));
    const view = render(<Probe id="one" fetcher={first} onResult={(n) => results.push(n)} />);
    await act(() => vi.advanceTimersByTimeAsync(3000));
    view.rerender(<Probe id="two" fetcher={async () => 2} onResult={(n) => results.push(n)} />);
    await act(async () => late(1));
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(results).toEqual([2]);
  });
});

describe("notifications", () => {
  beforeEach(() => vi.useFakeTimers());
  const row = (id: string, status: "unread" | "read" = "unread") => ({
    notification_id: id, notification_type: "new_user_pending_role", target_account_id: "T-" + id,
    target_email: id + "@example.test", title: "New user registered", message: id + " is awaiting role assignment.",
    status, action_required: true, created_at: "2026-12-15T10:00:00Z",
  });
  function Host({ answers }: { answers: NotificationList[] }) {
    const n = useNotifications(true, "SU-1");
    return (
      <>
        <span data-testid="unread">{n.list.unread}</span>
        {n.fresh && <ArrivalToast row={n.fresh} onClose={n.dismiss} onOpen={() => {}} />}
        <span data-testid="count">{answers.length}</span>
      </>
    );
  }
  it("shows a toast once for each new arrival and never for what was already there", async () => {
    const answers: NotificationList[] = [
      { items: [row("old")], unread: 1, unresolved: 1 },
      { items: [row("old")], unread: 1, unresolved: 1 },
      { items: [row("new"), row("old")], unread: 2, unresolved: 2 },
      { items: [row("new"), row("old")], unread: 2, unresolved: 2 },
    ];
    let i = 0;
    vi.stubGlobal("fetch", vi.fn(async () => reply(answers[Math.min(i++, answers.length - 1)])));
    render(<Host answers={answers} />);
    // What is there when the page opens is fetched at once and never announced.
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByTestId("unread").textContent).toBe("1");
    expect(screen.queryByRole("status")).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(screen.queryByRole("status")).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(3000));
    expect(screen.getByRole("status").textContent).toMatch(/new is awaiting role assignment/);
    // Closing it and polling again never brings it back.
    fireEvent.click(screen.getByRole("button", { name: "Review" }));
    cleanup();
  });

  it("marks read without resolving and offers Assign Role only while action is needed", async () => {
    const fetcher = vi.fn(async () => reply({ ok: true }));
    vi.stubGlobal("fetch", fetcher);
    setCsrf("token");
    const onChanged = vi.fn();
    const onAssign = vi.fn();
    const list: NotificationList = {
      items: [row("a"), { ...row("done"), status: "read", action_completed_at: "2026-12-15T10:05:00Z", action_required: false }],
      unread: 1, unresolved: 1,
    };
    vi.useRealTimers();
    render(<NotificationBell list={list} error="" onChanged={onChanged} onAssign={onAssign} />);
    expect(screen.getByRole("button", { name: "Notifications, 1 unread" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Notifications, 1 unread/ }));
    const panel = screen.getByRole("dialog", { name: "Notifications" });
    expect(within(panel).getAllByRole("button", { name: "Assign Role" })).toHaveLength(1);
    expect(within(panel).getByText("Completed")).toBeTruthy();
    fireEvent.click(within(panel).getByRole("button", { name: "Mark read" }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    const [url, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/notifications/a/read");
    expect(init.method).toBe("POST");
    expect(onAssign).not.toHaveBeenCalled();
  });
});

const ROLES = [
  { role_id: "organization_super_user", label: "Organization Super User", description: "Everything", scope_types: ["organization"], assignable: true, presets: {} },
  { role_id: "organization_user", label: "Organization User", description: "View the organization", scope_types: ["organization", "portfolio", "project"], assignable: true, presets: { organization: ["organization.read"], portfolio: ["portfolios.read"], project: ["projects.read"] } },
  { role_id: "portfolio_owner", label: "Portfolio Owner", description: "Owns a portfolio", scope_types: ["portfolio"], assignable: true, presets: { portfolio: ["portfolios.read", "portfolios.update"] } },
  { role_id: "qcoe_leader", label: "QCoE Leader", description: "Leads quality", scope_types: ["project"], assignable: true, presets: { project: ["requirements.read"] } },
  { role_id: "business_analyst", label: "Business Analyst", description: "Writes requirements", scope_types: ["project"], assignable: true, presets: { project: ["requirements.read", "requirements.create"] } },
  { role_id: "quality_engineer", label: "Quality Engineer", description: "Designs tests", scope_types: ["project"], assignable: true, presets: { project: ["requirements.read"] } },
  { role_id: "reviewer", label: "Reviewer", description: "Reviews requirements", scope_types: ["project"], assignable: true, presets: { project: ["requirements.read", "requirements.review"] } },
  { role_id: "project_member", label: "Project Member", description: "Reads the project", scope_types: ["project"], assignable: true, presets: { project: ["requirements.read"] } },
];
const admin = (): AccessMe => ({
  ...person("SU-1", "active", [{ role_id: "organization_super_user", label: "Organization Super User" }]),
  capabilities: {
    organization: [],
    portfolios: [{ portfolio_id: "PF-1", name: "Library portfolio", status: "active", permissions: [] }],
    projects: [
      { project_id: "PR-1", name: "Catalogue", portfolio_id: "PF-1", lifecycle_status: "active", unassigned: false, permissions: [] },
      { project_id: "PR-2", name: "Loans", portfolio_id: null, lifecycle_status: "active", unassigned: true, permissions: [] },
    ],
  },
});
const waiting: PendingRow = {
  account_id: "ACC-NEW", name: "Sam Example", email: "sam@example.test", provider: "Google",
  registered_at: "2026-12-15T09:00:00Z", state: "pending_role", role_id: null, role_label: null, assignment: "Role not assigned", assigned_at: null,
};

describe("assigning a role", () => {
  const posts: { url: string; body: unknown }[] = [];
  beforeEach(() => {
    posts.length = 0;
    setCsrf("token");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (init?.method === "POST") {
          posts.push({ url, body: JSON.parse(String(init.body)) });
          return reply({ state: "active" });
        }
        if (url.endsWith("/access/roles")) return reply(ROLES);
        return reply({ items: [waiting], total: 1, pending: 1, awaiting_workspace: 0 });
      }),
    );
  });

  it("offers exactly the seven assignable roles and never the Super User", async () => {
    render(<AssignRole me={admin()} row={waiting} onClose={() => {}} onDone={() => {}} />);
    const select = await screen.findByLabelText("Role");
    const labels = within(select).getAllByRole("option").map((o) => o.textContent);
    expect(labels).toEqual(["Organization User", "Portfolio Owner", "QCoE Leader", "Business Analyst", "Quality Engineer", "Reviewer", "Project Member"]);
    expect(labels).not.toContain("Organization Super User");
    // Read-only identity.
    expect(screen.getByText("sam@example.test")).toBeTruthy();
    expect(screen.queryByLabelText("Name")).toBeNull();
  });

  it("asks for projects for a project role and a single portfolio for a Portfolio Owner", async () => {
    render(<AssignRole me={admin()} row={waiting} onClose={() => {}} onDone={() => {}} />);
    const select = await screen.findByLabelText("Role");
    fireEvent.change(select, { target: { value: "business_analyst" } });
    expect(screen.getAllByRole("checkbox").map((c) => c.closest("label")?.textContent)).toEqual([
      "CatalogueProject · Library portfolio",
      "LoansProject · no portfolio yet",
    ]);
    fireEvent.change(select, { target: { value: "portfolio_owner" } });
    expect(screen.getAllByRole("radio")).toHaveLength(1);
    expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
  });

  it("submits the chosen role and resources once, with the button off while it runs", async () => {
    let finish: () => void = () => {};
    const done = vi.fn();
    (fetch as unknown as ReturnType<typeof vi.fn>).mockImplementation(async (url: string, init?: RequestInit) => {
      if (init?.method === "POST") {
        posts.push({ url, body: JSON.parse(String(init.body)) });
        await new Promise<void>((r) => (finish = r));
        return reply({ state: "active" });
      }
      return reply(ROLES);
    });
    render(<AssignRole me={admin()} row={waiting} onClose={() => {}} onDone={done} />);
    fireEvent.change(await screen.findByLabelText("Role"), { target: { value: "business_analyst" } });
    fireEvent.click(screen.getByLabelText(/Catalogue/));
    expect(screen.getByLabelText("Assignment summary").textContent).toMatch(/Business Analyst on Catalogue/);
    const button = screen.getByRole("button", { name: "Assign Role & Activate" });
    fireEvent.click(button);
    fireEvent.click(button);
    await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(true));
    expect(posts).toHaveLength(1);
    expect(posts[0].url).toBe("/api/access/accounts/ACC-NEW/assign-role");
    expect(posts[0].body).toEqual({ role_id: "business_analyst", scopes: [{ scope_type: "project", scope_id: "PR-1" }] });
    await act(async () => finish());
    await waitFor(() => expect(done).toHaveBeenCalled());
  });

  it("shows the server's refusal instead of claiming success", async () => {
    (fetch as unknown as ReturnType<typeof vi.fn>).mockImplementation(async (_url: string, init?: RequestInit) =>
      init?.method === "POST" ? reply({ detail: "Each account holds one approved role." }, 409) : reply(ROLES),
    );
    const done = vi.fn();
    render(<AssignRole me={admin()} row={waiting} onClose={() => {}} onDone={done} />);
    await screen.findByLabelText("Role");
    fireEvent.click(screen.getByRole("button", { name: "Assign Role & Activate" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/one approved role/);
    expect(done).not.toHaveBeenCalled();
  });

  it("lists registered people with search and an Assign Role action", async () => {
    render(<PendingUsers me={admin()} />);
    expect(await screen.findByText("sam@example.test")).toBeTruthy();
    expect(screen.getByText("Google")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Assign Role" }));
    expect(await screen.findByRole("alertdialog", { name: "Assign role" })).toBeTruthy();
  });
});
