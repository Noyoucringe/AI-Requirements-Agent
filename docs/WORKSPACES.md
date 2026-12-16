# Role-based workspaces

The application offers one workspace per supported role: Organization Super User, Organization User, Portfolio Owner, QCoE Leader, Business Analyst, Quality Engineer, Reviewer and Project Member. A workspace is a view. It never grants access: every operation is authorized on the server from the person's memberships.

## How a workspace is chosen

1. After sign-in the client calls `GET /api/access/me`. The answer carries `access.state` (`pending_role`, `awaiting_assignment`, `active`, `revoked`, `suspended` or `inconsistent`), the person's one `primary_role` and `workspaces`.
2. Only `active` opens a workspace. Every other state shows the "Awaiting role assignment" page (or the matching message), with no navigation and no data. That page polls `GET /api/access/me` about every 3 seconds, backs off on failures, and moves into the workspace by itself when the state becomes `active`, announcing it once.
3. **There is no role switching.** Each account holds one approved role (many resource memberships under it are allowed). The header shows the role as a label; the dropdown and `PUT /api/access/workspace` are removed, and the server ignores any stored preference for a role. A person who needs a different role is changed by an administrator.
4. The address carries `#/<role>/<page>`. It is a request only: an address naming a workspace the person does not hold, or a page whose permission is missing, returns to the person's own workspace home with a notice. A pending person typing any address still sees the waiting page.
5. A local operator with authentication disabled keeps the original navigation.

### Onboarding

A person who signs in with Google for the first time gets an account with no role. The Super User sees a persistent notification (bell, unread badge and, once, a toast), opens **Pending users** (or the notification's Assign Role) and picks one of seven roles (never Super User) and the real portfolios or projects it applies to. Assigning is a recoverable sequence (claim, memberships, finalize) that grants nothing until every record exists. The Super User's Projects page shows administrative metadata only; it does not expose requirement content.

## Where things live

| Path | Purpose |
| --- | --- |
| `frontend/src/access/` | `model.ts` (the `/access/me` types, per-role permissions) and `route.ts` (address parsing and authorization of a route) |
| `frontend/src/workspaces/<role>/index.tsx` | One folder per role: its navigation and pages, available actions, permissions and dashboard |
| `frontend/src/workspaces/registry.ts`, `types.ts` | The eight definitions and their shared types |
| `frontend/src/layouts/` | Sidebar, workspace switcher and the body of a workspace page |
| `frontend/src/dashboards/` | Each role's own dashboard (`roles.tsx`), shared figure tiles, work-area tiles and row lists (`parts.tsx`), and the loaders for people and test-design figures (`data.ts`) |
| `frontend/src/components/shared/` | Planned-page notice and figure helpers |

A page either opens an existing, working screen (`native`) or is shown as planned. A planned page states that plainly, lists the actions it will offer with the permission each needs, and shows no numbers. Dashboard figures come only from data the caller may read; a withheld figure is a dash, never zero.

## Administration views

A page may carry `view` instead of `native`. `people` lists one family of access (`organization_users`, `portfolio_users`, `project_users`) from `GET /api/access/users`; revoke, restore and remove show only where the server's `can` flags allow, each after a confirmation. "Add access" offers only the roles `GET /api/access/roles` marks assignable and the scopes the caller holds. `audit` shows `GET /api/access/audit`, read-only. `structure` shows customers, business units and portfolios and offers creation only where `can` allows.

## Portfolio board

The Super User's Administration group has a **Portfolio board** (also opened from the Control Center tile and from the "Projects without a portfolio" figure). It shows an Unassigned projects tray and one card per portfolio the caller may see. A project moves by dragging it onto a card or the tray, or with its **Move** button, which opens a dialog with a portfolio selector and works from the keyboard and on touch. Either way the dialog first asks the server what the move changes, names anyone whose portfolio-level access starts or ends, and applies the move only on confirmation; the board updates after the server acknowledges, and a refusal (permission, stale view) is shown as the server worded it. **New portfolio** takes a name, an optional description, customer, business unit and owner; the portfolio is created first and, if the owner step then fails, the message says so. Controls appear only when the server says they are allowed (`can.create_portfolio`, and `projects.update` on each project); the server decides everything again on the request. No schema change and no migration.

## Test design views

A page may carry `view: { kind: "testdesign", panel }` with panel `scenarios`, `cases`, `ac`, `coverage`, `trace`, `submit`, `review` or `tests`. Each lists only the projects whose permissions include the one that panel needs, always sends `project_id`, shows server errors rather than empty lists, and offers authoring, submit, return, approve, reject and delete only where the server's permission for that project allows. Writing scenarios and cases with a model is planned and the pages say so.

## Current status

The Business Analyst workspace reuses the existing generation, review, approved, rejected and history screens. Administration pages are wired (Phase D). Test design (scenarios, cases, criteria mapping, submit and review), coverage and traceability are wired (Phase E) as `testdesign` views, limited per project by the permissions the server reports. Reports, Ask Your Project, access requests, version comparison and project-member activity are planned and marked as such.

`backend/tests/test_workspace_permissions.py` fails when a workspace names a permission the server does not define.

## Dashboards

Every workspace has its own dashboard, not a generic metrics page. The two organization roles share the Organization Control Center (the Organization User's is titled "Delegated overview"); the other six each have their own layout of headline figures, work-area tiles and a "needs attention" list.

- Figures are limited by the **active workspace's own permissions and scope**. The Organization Super User holds every permission, so its dashboard and pages carry every figure and every workflow; every other role sees only what its own preset allows.
- Tiles open the existing working pages. The Organization Super User workspace lists only pages that work: nothing planned, locked or disabled appears in its navigation or tiles, and its Add controls are always clickable and say what is missing instead of silently doing nothing. Other roles may still show a planned page tagged Planned; planned actions are shown as text, never as a button that does nothing.
- A figure the role may not read, or that failed to load, is a dash with the reason beneath it, never zero. Figures with no data source yet (for example pending portfolio actions) are dashes marked planned.
- Super User and Organization User dashboards offer no Generate or Review Requirements actions.
- When a different account signs in on the same browser, the previous account's address and remembered project are dropped. Route guards are unchanged: an address the person does not hold still falls back to their own workspace with a notice.
