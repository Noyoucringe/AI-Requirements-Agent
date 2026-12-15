# Role workflow specification

This is the analysis of the internal role-based interactive prototype and of the written brief that accompanies it, and the decisions taken where they disagree or say nothing. The prototype file itself is confidential company material and is not in this repository. Only conclusions are recorded here.

How to read this document: the prototype is a single HTML page whose data is held in JavaScript arrays and whose buttons mostly raise a confirmation toast. **A page being visible is not permission to perform every action on it.** Explicit business restrictions in the prototype (for example "Organization User cannot modify another organization user") are treated as more authoritative than the demo handlers around them. The enforced rules are in [ROLE_PERMISSION_MATRIX.md](ROLE_PERMISSION_MATRIX.md) and [RBAC_ARCHITECTURE.md](RBAC_ARCHITECTURE.md).

## 1. Business roles

The prototype logs in as one of five **workspaces**, selected by a role drop-down and a shared demo password. Nine **roles** sit behind them.

| Workspace (prototype) | Roles that open it | Where the role is held | Purpose |
|---|---|---|---|
| Organization Super User | Organization Super User | Organization | Organization-level control: organization users, role grants, access and governance. Bootstrapped by the server, never created through the API. |
| Organization User | Organization User | Organization, portfolio or project | Creates portfolio and project users, assigns permissions and manages portfolio-user access inside the scope the Super User assigned. |
| Portfolio Owner | Portfolio Owner | Portfolio | Manages one portfolio, creates portfolio users, allocates project access and reviews portfolio-level actions. |
| QCoE Leader | QCoE Leader (client or stakeholder) | Project | Reviews quality, requirements and test design in assigned projects. Administers nobody. |
| Project User | Business Analyst, Quality Engineer, QE Lead, Reviewer, Project Member | Project | Works inside assigned projects. What a person may do depends on their individual role and grants. |

The prototype names five project-level roles in its headings ("BA / QE / Reviewer / Member") and the brief adds **QE Lead**. The prototype's only project-user rows are a Business Analyst and a Quality Engineer, so QE Lead, Reviewer and Project Member permissions are not defined by it. See the ambiguities in section 9.

## 2. Resource scopes

```text
organization
  └─ client ── business unit            (organizational metadata, not an authorization scope)
  └─ portfolio
       └─ project
            └─ feature, release, discovery session, requirement, test design, ...
```

* A membership binds one account to one scope with one role. The scope is the organization, one portfolio or one project.
* Authority flows **down only**: a grant at the organization covers every portfolio and project, a grant at a portfolio covers its projects, a grant at a project covers that project.
* A role at a project says nothing about its portfolio or about sibling projects. A Portfolio Owner of one portfolio has no authority over another.
* Clients and business units describe who the work is for. They carry no permissions of their own, because the prototype grants nothing at those levels.

## 3. Navigation and pages

The prototype defines each workspace's `nav` list. The server returns the same information as capabilities; the client renders only what the server returns.

| Page | Super User | Org User | QCoE Leader | Portfolio Owner | Project User |
|---|:-:|:-:|:-:|:-:|:-:|
| Overview | yes | yes | yes | yes | yes |
| Organization Users & Roles | yes | view | | | |
| Organization Structure | yes | | | | |
| Portfolio Management | yes | yes | | yes (correction) | |
| Portfolio Users | yes | yes | | yes | |
| Projects Management | yes | yes | yes | yes | yes |
| Project Users & Permissions | via project (correction) | yes | | yes | |
| Enterprise Integrations | yes | yes | | | |
| Security & Audit | yes | yes | | | |
| My Portfolio | | | yes | yes | |
| My Actions & Approvals | | | yes | yes | yes |
| Requirements Register | | | yes | yes | yes |
| Discovery & Intake | | | yes | yes | yes |
| Test Design & Review | | | yes | yes | yes |
| Coverage Intelligence | | | yes | yes | yes |
| Traceability Foundation | | | yes | yes | yes |
| Project Quality Snapshot | | | yes | yes | yes |
| Ask Your Project | | | yes | yes | yes |
| Phase 1 Reports | | | yes | yes | |
| My Profile & Access | yes | yes | yes | yes | yes |

Notes and corrections to the prototype:

* **Organization Users & Roles for an Organization User is read-only.** The prototype lists the page but its flag `canOrgUsers` is false, and its handlers refuse create, modify, revoke and delete with explicit messages.
* **Portfolio Management is missing from the Portfolio Owner's sidebar** although the role manages a portfolio. It is added.
* **The Super User has no direct "Project Users & Permissions" entry** although the role has project-user administration. It is reached through project management.
* The prototype's Project User navigation has no "Phase 1 Reports" entry. Milestone 2 follows the prototype; the report-read permission exists in the presets for later use.
* Project User navigation is filtered further by the individual role and permissions. A Project Member sees read-only pages; a Quality Engineer sees Test Design; and so on.
* "Search, History, Help, Account and Settings" in the existing application remain available where the account is authorized for them. Settings (provider configuration) require `settings.manage`.

## 4. Administrative responsibilities

| Responsibility | Super User | Org User | Portfolio Owner | QCoE Leader | Project roles |
|---|:-:|:-:|:-:|:-:|:-:|
| Create / modify / revoke organization users | yes | no | no | no | no |
| Create / modify / revoke portfolio users | yes | in assigned portfolios | own portfolio | no | no |
| Create / modify / revoke project users | yes | in assigned scope | own portfolio's projects | no | no |
| Manage clients, business units, hierarchy | yes | no | no | no | no |
| Create portfolios and assign portfolio owners | yes | no | no | no | no |
| Create, update, activate projects | yes | in assigned scope | own portfolio | no | no |
| Manage integrations | yes | view | no | no | no |
| View audit | yes | assigned scope | own portfolio | no | no |
| Configure the AI provider and limits | yes | no | no | no | no |

Prototype statements that fix these rules: "Only the Organization Super User can revoke organization user access", "Only the Organization Super User can delete organization users", "Only [the Super User] can create organization users", "Organization User cannot modify another organization user", and the `canPortfolioUsers` / `canProjectUsers` flags (true for Super User, Organization User and Portfolio Owner; false for QCoE Leader and Project User).

## 5. Allowed and prohibited actions

Rules that hold for every role:

1. Nobody modifies their own access. Nobody grants more than they hold.
2. The Organization Super User role is never assignable through the API.
3. A role can only assign the roles listed for it, and only delegate the content permissions listed for it.
4. A permission is never inferred from navigation, from a request body, or from anything the browser stores. It is resolved from active memberships on every request, so revoking a membership ends access immediately, even for an open session.
5. Content decisions on requirements need an explicit decision permission or an assigned review action (section 7). Seeing a requirement, editing it, or holding the Reviewer role is not authority to approve it.

Content actions by role (presets; an administrator may add or remove individual content permissions):

| Action | BA | QE | QE Lead | Reviewer | Member | QCoE Leader | Portfolio Owner |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| View requirements and discovery | yes | requirements | yes | yes | yes | yes | yes |
| Add sources, run extraction, promote candidates | yes | no | no | no | no | no | no |
| Create, edit, rewrite, reevaluate requirements | yes | no | no | no | no | no | no |
| Submit for review | yes | no | no | no | no | no | no |
| Review requirements and add comments | no | no | no | yes | no | yes | yes |
| Approve, reject, request changes (direct) | grant only | grant only | grant only | grant only | grant only | grant only | grant only |
| Approve an assigned action | no | no | no | grant only | no | no | yes |
| Generate and edit test scenarios and cases | no | yes | yes | no | no | no | no |
| Review test design | no | no | yes | yes | no | yes | yes |
| Read coverage, traceability, quality, reports | yes | yes | yes | yes | yes | yes | yes |

"grant only" means no preset contains the permission: it comes from an explicit grant or from the migration of a legacy project owner. A Reviewer in particular reviews assigned artifacts but decides only after an administrator explicitly grants decision permissions (provisional policy, Milestone 1.1). The exact content is in the generated matrix.

## 6. Resource scopes of each page

* **Dashboards** count only what the caller may reach. A QCoE Leader sees assigned projects only; a Portfolio Owner sees their portfolio; the organization workspaces see the organization. Nothing is counted across a boundary the caller cannot read.
* **Listings** (projects, requirements, analyses, users, audit) are filtered by scope on the server. A missing resource and an unauthorized one are both reported as not found, so identifiers cannot be probed.
* **User lists** show people with access inside the scope the caller administers, and nothing wider.

## 7. Workflow transitions

### Project lifecycle

```text
setup ──activate──► active ──archive──► archived
                       ▲                    │
                       └──────activate──────┘
```

New projects start in **setup**. A project is activated deliberately, by someone with `projects.activate`, after its setup is confirmed. Analyses can run only in an **active** project. The prototype's text "Project draft created. Continue to AI-assisted setup review." and its "setup" portfolio status are the basis for this.

### Discovery to controlled requirement

```text
source ──extract (AI)──► candidate ──review──► promote ──► requirement (pending)
```

Candidates are proposals. Promotion is a separate, authorized, audited step; it is idempotent. This is part of Milestone 3.

### Requirement decision

```text
pending ──approve──► approved (frozen; new version needed to change)
   │  ▲
   │  └─ changes requested / rewrite confirmed ── back to pending, version + 1
   └──reject──► rejected
```

Approved content is immutable. Two paths decide a requirement: a **direct** decision by someone holding the decision permission, and an **assigned** decision by a Portfolio Owner, or by a Reviewer who was explicitly granted `actions.approve`, on an open action assigned to them at the current version. The assigned path, a stale-version guard and the My Actions queue arrive with Milestone 3; Milestone 1 enforces the permission on every existing decision route.

### Access lifecycle

```text
(none) ──grant──► active ──revoke──► revoked ──restore──► active
                     │                  │
                     └──remove access───┴──► removed (record kept for audit; a new grant creates a new membership)
```

An invitation for an unknown email is held until that person registers (section 10 of [RBAC_ARCHITECTURE.md](RBAC_ARCHITECTURE.md)).

## 8. Prototype features that are only simulated

These are shown in the prototype with sample data or a toast. They must not be treated as existing business behaviour.

| Prototype behaviour | Reality |
|---|---|
| A demonstration sign-in that accepts any email and a fixed password, and a role drop-down that chooses the workspace | Simulation. Identity comes from the existing authentication; the workspace is derived from real memberships. No demo credentials exist anywhere in this product. |
| Hard-coded users, requirements, actions, dashboard counts and percentages | Sample data. Every figure is computed from the database for the caller's scope. |
| "Create organization user" button on the Organization User dashboard | Insecure handler: it contradicts `canOrgUsers: false` and is refused with a message. Not implemented for that role. |
| "Delete ... and remove their demo access" | Deletes from an array. Replaced by remove-access, which keeps the record. |
| Permission editing, revocation and the "demo audit trail" | Array edits. Replaced by validated, delegation-checked changes and a persistent audit log. |
| Integrations (Jira, Azure DevOps, Teams, Google Meet), imports, exports, scenario generation, coverage evaluation, Ask Your Project, reports | Toasts or canned output. These belong to later increments; the pages show an honest "not available" state until then. |
| Client and business-unit editors | "Opened in demo". Implemented only as organizational structure maintenance. |

## 9. Conflicts, gaps and the decisions taken

| # | Observation | Decision |
|---|---|---|
| 1 | Org User has the Organization Users page but cannot manage organization users. | Read-only. The role administers portfolio and project users within the scope the Super User assigned. |
| 2 | The prototype never says where an Organization User's reach comes from. | An Org User holds the role at organization scope (view only) plus a membership per portfolio or project the Super User assigns. |
| 3 | The brief says the QCoE Leader is created by the organization administrator, with no scope. | A QCoE Leader is bound to specific projects. It holds no organization or portfolio authority, and is not an administrator. |
| 4 | Portfolio Owner "creates portfolio users" and allocates project access; the prototype does not say whether this includes other Portfolio Owners. | No. Creating a Portfolio Owner needs `portfolios.assign_owner`, which only the Super User holds. A Portfolio Owner may add QCoE Leaders and project roles in their own portfolio. |
| 5 | Super User and Org User have no requirement permissions in the prototype. | They hold none by default; they administer access and structure, and may delegate grantable content permissions inside their scope without exercising them. The legacy migration gives the designated Super User no content permissions either; project ownership is preserved separately as a project-scoped membership, and organization-wide content needs the explicit `--grant-content` choice. |
| 6 | Permissions of QE Lead, Reviewer and Project Member are not defined by the prototype. | Conservative presets, pending business confirmation (see the matrix). |
| 7 | Who may approve is not stated beyond "Review approvals" and the assigned-action table. | Approval needs an explicit decision permission or an assigned action. The QCoE Leader has review but not approve. |
| 8 | "Delete" appears for users. | Access is removed, not erased, so history and audit stay intact. |
| 9 | The prototype's audit trail is a toast. | Audit entries are written for every administrative change and are visible only within the viewer's reach. Database-level immutability is not enforced (limitation). |
| 10 | Project Users & Permissions has no entry for the Super User. | Reached from project management. |
| 11 | Existing single-tenant data has no portfolios. | Existing projects stay in an identified legacy / unassigned scope. No portfolio or client is invented. |

## 10. Milestone scope

| Milestone | Content |
|---|---|
| 1 | This analysis, the permission model and matrix, the schema (v8) and an explicit, idempotent migration, the centralized fail-closed authorization, and authentication and membership integration. |
| 2 | Role-specific shell and navigation, user management, organization structure, portfolios and projects, role dashboards, My Profile & Access. |
| 3 | Discovery & Intake, the Requirements Register, candidate promotion, review assignments and governed decisions, audit of decisions, and RAG authorization. |
| 4, 5 | Test design, coverage, traceability, quality snapshot, Ask Your Project, reports and integrations. Nothing in Milestones 1 to 3 depends on them. |

## 11. Provisional business rules in force

Accepted as provisional and enforced by the registry and tests; each is revisited when the business confirms.

* QE Lead manages and reviews project test-design activities. Reviewer reviews assigned artifacts and needs explicit decision permissions. Project Member is read-only by default.
* Organization User cannot administer organization-level users but performs delegated portfolio and project administration within assigned scope.
* Portfolio Owner cannot create another Portfolio Owner by default.
* Organization Super User has full administrative permissions; content permissions are granted separately.
* Administrative delegation and content operation are separate. A delegator may grant a grantable content permission it does not exercise, but only from one authorized membership and only within its own resource scope; nobody changes their own access.
* `requirements.request_changes` is deferred until its review workflow exists.
