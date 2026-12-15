# Role-based workspaces

The application offers one workspace per supported role: Organization Super User, Organization User, Portfolio Owner, QCoE Leader, Business Analyst, Quality Engineer, Reviewer and Project Member. A workspace is a view. It never grants access: every operation is authorized on the server from the person's memberships.

## How a workspace is chosen

1. After sign-in the client calls `GET /api/access/me`. The answer lists the person's active memberships, `workspaces` (one entry per role held, in the fixed role order) and `workspace_role` (the remembered or first workspace).
2. The client opens that workspace. A person with several roles gets a switcher that lists only the roles they hold. `PUT /api/access/workspace` with `role_id` remembers the choice and refuses a role the person does not hold.
3. The address carries `#/<role>/<page>`. It is a request only: an address naming a workspace the person does not hold, or a page whose permission is missing or that is locked for the role, returns to the person's own workspace home with a notice.
4. An account with no memberships sees an explanation, not a workspace. A local operator with authentication disabled keeps the original navigation.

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

## Test design views

A page may carry `view: { kind: "testdesign", panel }` with panel `scenarios`, `cases`, `ac`, `coverage`, `trace`, `submit`, `review` or `tests`. Each lists only the projects whose permissions include the one that panel needs, always sends `project_id`, shows server errors rather than empty lists, and offers authoring, submit, return, approve, reject and delete only where the server's permission for that project allows. Writing scenarios and cases with a model is planned and the pages say so.

## Current status

The Business Analyst workspace reuses the existing generation, review, approved, rejected and history screens. Administration pages are wired (Phase D). Test design (scenarios, cases, criteria mapping, submit and review), coverage and traceability are wired (Phase E) as `testdesign` views, limited per project by the permissions the server reports. Reports, Ask Your Project, access requests, version comparison and project-member activity are planned and marked as such.

`backend/tests/test_workspace_permissions.py` fails when a workspace names a permission the server does not define.

## Dashboards

Every workspace has its own dashboard, not a generic metrics page. The two organization roles share the Organization Control Center (the Organization User's is titled "Delegated overview"); the other six each have their own layout of headline figures, work-area tiles and a "needs attention" list.

- Figures are limited by the **active workspace's own permissions and scope**. A person who is both Organization Super User and Business Analyst sees no requirement counts on the Super User dashboard; those appear only in the Business Analyst workspace.
- Tiles open the existing working pages. A page that is only a preview of a planned module is tagged Planned on its tile and Soon in the sidebar.
- A figure the role may not read, or that failed to load, is a dash with the reason beneath it, never zero. Figures with no data source yet (for example pending portfolio actions) are dashes marked planned.
- Super User and Organization User dashboards offer no Generate or Review Requirements actions.
- When a different account signs in on the same browser, the previous account's address and remembered project are dropped. Route guards are unchanged: an address the person does not hold still falls back to their own workspace with a notice.
