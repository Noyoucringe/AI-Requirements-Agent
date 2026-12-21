import { useState } from "react";
import { Activity, Boxes, BookOpenCheck, Building2, CheckCircle2, ClipboardCheck, ClipboardList, FileSearch, FileText, FolderTree, GitBranch, Inbox, Layers, ListChecks, MessageSquare, Network, ScrollText, ShieldCheck, Sparkles, TestTube2, UserPlus, Users, Gauge, GitCompare, History as HistoryIcon, Lock } from "lucide-react";
import { PageHeader, Note, Panel, Spinner } from "../ui";
import { holdsAny, portfoliosForRole, scopesOf } from "../access/model";
import { sumCount } from "../components/shared/figures";
import type { DashboardProps } from "../workspaces/types";
import { loadPeople, loadTestFigures, share, type PeopleSummary, type TestFigures } from "./data";
import { figure, RowList, StatGrid, useAsync, WorkTiles, type Row, type Stat } from "./parts";
import { usePendingCount } from "../admin/PendingUsers";
import { TestingEnvironments } from "../functional/TestingEnvironments";
import { TestingSession } from "../functional/TestingSession";

const plural = (n: number, one: string, many = one + "s") => `${n} ${n === 1 ? one : many}`;

function Frame({
  props, title, intro, action, children,
}: {
  props: DashboardProps; title: string; intro: string; action?: { label: string; page: string; requires: string }; children: React.ReactNode;
}) {
  const { def, me, go, held, catalogError } = props;
  const scopes = scopesOf(me, def.role);
  const page = action && def.pages.find((p) => p.key === action.page);
  const canAct = !!page && !page.locked && held.has(action!.requires) && holdsAny(held, page.anyOf);
  return (
    <>
      <PageHeader
        title={title}
        description={intro}
        meta={
          scopes.length ? (
            <span>
              {def.label} access: {scopes.map((s) => `${s.scope_name || s.scope_id} (${s.scope_type})`).join(" · ")}
            </span>
          ) : undefined
        }
        actions={
          canAct && action ? (
            <button type="button" className="btn primary" onClick={() => go(action.page)}>
              <UserPlus aria-hidden />
              {action.label}
            </button>
          ) : undefined
        }
      />
      {catalogError && (
        <div className="mb">
          <Note tone="bad" role="alert">
            Some figures could not be loaded: {catalogError} They are unavailable, not zero.
          </Note>
        </div>
      )}
      {children}
    </>
  );
}

function Split({ left, right }: { left: React.ReactNode; right: React.ReactNode }) {
  return (
    <div className="dash-split">
      {left}
      {right}
    </div>
  );
}

/** The ids of the projects this role reaches that the role itself may read. */
const projectIds = (p: DashboardProps) => p.catalog.projects.map((x) => x.project_id);

/** Portfolio and lifecycle facts for those projects, from the server's capability list. */
const capsFor = (p: DashboardProps) => {
  const ids = new Set(projectIds(p));
  return p.me.capabilities.projects.filter((c) => ids.has(c.project_id));
};

/** Test-design figures for the projects of this role, requesting only what the role may read. */
function useTestFigures(props: DashboardProps) {
  const { held } = props;
  const want = {
    scenarios: held.has("test_scenarios.read"),
    cases: held.has("test_cases.read"),
    coverage: held.has("coverage.read") && held.has("requirements.read"),
  };
  const ids = projectIds(props);
  const on = (want.scenarios || want.cases || want.coverage) && ids.length > 0 && !props.catalogLoading;
  return { want, state: useAsync<TestFigures>(() => loadTestFigures(ids, want), on, ids.join(",") + JSON.stringify(want)) };
}

const unavailable = (s: { error: string; loading: boolean }) => (s.loading ? "Loading" : s.error ? "Unavailable" : undefined);

/* ----- Organization Super User and Organization User: the Organization Control Center ----- */

export function OrganizationControlCenter({ props, delegated }: { props: DashboardProps; delegated: boolean }) {
  const { me, def, held, catalog, catalogLoading } = props;
  const portfolios = portfoliosForRole(me, def.role);
  const [started, setStarted] = useState(0);
  const canPeople = held.has("organization_users.read");
  const people = useAsync<PeopleSummary>(() => loadPeople("organization_users"), canPeople, def.role);
  const canProjects = held.has("projects.read");
  const unassigned = capsFor(props).filter((p) => !p.portfolio_id);
  const peopleValue = people.data ? people.data.people : "–";
  const canAssign = held.has("organization_users.create");
  const waiting = usePendingCount(canAssign, me.account.account_id ?? "");
  const stats: Stat[] = [
    ...(canAssign
      ? [
          {
            icon: UserPlus, label: "Pending users", value: waiting.count ? waiting.count.pending : "–",
            sub: waiting.error ? "Could not be loaded" : waiting.count ? (waiting.count.pending ? "Awaiting a role" : "Nobody is waiting") : "Loading",
            tone: (waiting.count?.pending ? "warn" : undefined) as Stat["tone"], onOpen: () => props.go("pending"),
          },
        ]
      : []),
    {
      icon: Users, label: "Organization users", value: peopleValue,
      sub: people.data ? `${people.data.invited} invited · ${people.data.revoked} revoked` : canPeople ? unavailable(people) : "Not available to this role",
    },
    { icon: Layers, label: "Portfolios", value: figure(held.has("portfolios.read"), portfolios.length), sub: portfolios.length ? undefined : "None created yet" },
    { icon: FolderTree, label: "Projects", value: figure(canProjects && !catalogLoading, catalog.projects.length), sub: "In your scope" },
    {
      icon: Network, label: "Projects without a portfolio", value: figure(canProjects && !catalogLoading, unassigned.length),
      sub: unassigned.length ? "Assign them to a portfolio" : "All assigned", tone: unassigned.length ? "warn" : "ok",
      onOpen: !delegated && unassigned.length ? () => props.go("board") : undefined,
    },
  ];
  const rows: Row[] = [
    ...(waiting.count?.pending ? [{ key: "pending-users", text: "New users are waiting for a role", tag: String(waiting.count.pending), tone: "warn" as const }] : []),
    ...(waiting.count?.waiting ? [{ key: "awaiting-workspace", text: "Users have a role but no workspace yet", tag: String(waiting.count.waiting), tone: "warn" as const }] : []),
    ...unassigned.map((p) => ({ key: p.project_id, text: p.name, tag: "No portfolio", tone: "warn" as const })),
  ];
  return (
    <Frame
      props={props}
      title={delegated ? "Delegated overview" : "Organization Control Center"}
      intro={
        delegated
          ? "Administration within the scope an Organization Super User delegated to you."
          : "Organization-level control of people, portfolios, projects and audit, plus every requirement and test-design capability."
      }
      action={delegated ? { label: "Add portfolio user", page: "pusers", requires: "portfolio_users.create" } : { label: "Add organization user", page: "users", requires: "organization_users.create" }}
    >
      {held.has("functional_tests.run_all") && <TestingSession key={started} />}
      {held.has("testing_environments.read") && catalog.projects.length > 0 && (
        <TestingEnvironments
          projects={catalog.projects.map((p) => ({ project_id: p.project_id, name: p.name }))}
          canManage={held.has("testing_environments.manage")}
          onStarted={() => setStarted((n) => n + 1)}
        />
      )}
      <StatGrid stats={stats} label={`${props.def.label} figures`} />
      <Split
        left={
          <Panel title="Administration quick actions" description="Each opens the page it names.">
            <WorkTiles
              props={props}
              tiles={
                delegated
                  ? [
                      { page: "orgusers", icon: Users, title: "Organization users", text: "See who holds organization access." },
                      { page: "pusers", icon: Layers, title: "Portfolio users", text: "People with access to portfolios." },
                      { page: "projects", icon: FolderTree, title: "Projects", text: "Project lifecycle and ownership." },
                      { page: "audit", icon: ScrollText, title: "Security and audit", text: "Review access and administrative activity." },
                      { page: "structure", icon: Building2, title: "Organization structure", text: "Customers, business units and portfolios." },
                    ]
                  : [
                      { page: "pending", icon: UserPlus, title: "Pending users", text: "Assign a role to people who just signed in." },
                      { page: "users", icon: Users, title: "Users and roles", text: "Add people, assign roles, revoke access." },
                      { page: "board", icon: Layers, title: "Portfolio board", text: "Create portfolios and drag projects into them." },
                      { page: "portfolios", icon: Layers, title: "Portfolios and projects", text: "Portfolios, owners, projects and their lifecycle." },
                      { page: "structure", icon: Building2, title: "Organization structure", text: "Customers, business units and portfolios." },
                      { page: "security", icon: ScrollText, title: "Security and audit", text: "Review access and administrative activity." },
                      { page: "intake", icon: Sparkles, title: "Generate requirements", text: "Add sources and generate requirements." },
                      { page: "register", icon: ClipboardList, title: "Requirements register", text: "Review, rewrite, approve and reject." },
                      { page: "scenarios", icon: TestTube2, title: "Test design", text: "Scenarios, cases, coverage and traceability." },
                    ]
              }
            />
          </Panel>
        }
        right={
          <div className="stack-v gap-md">
            <Panel title="People by role" description="Active organization users.">
              {!canPeople ? (
                <p className="meta">Your role cannot list organization users.</p>
              ) : people.loading ? (
                <Spinner label="Loading people" />
              ) : people.error ? (
                <Note tone="bad" role="alert">People could not be loaded: {people.error}</Note>
              ) : (
                <RowList
                  label="People by role"
                  empty="No organization users yet."
                  rows={(people.data?.byRole ?? []).map(([role, n]) => ({ key: role, text: role, tag: String(n) }))}
                />
              )}
            </Panel>
            <Panel title="Needs attention" description="Computed from current records.">
              <RowList label="Needs attention" empty="Nothing needs attention." rows={rows} />
            </Panel>
          </div>
        }
      />
    </Frame>
  );
}

/* ----- Portfolio Owner ----- */

export function PortfolioDashboard({ props }: { props: DashboardProps }) {
  const { me, def, held, catalog, catalogLoading } = props;
  const portfolios = portfoliosForRole(me, def.role);
  const canPeople = held.has("portfolio_users.read");
  const people = useAsync<PeopleSummary>(() => loadPeople("portfolio_users"), canPeople, def.role);
  const canContent = held.has("requirements.read");
  const life = new Map(capsFor(props).map((c) => [c.project_id, c.lifecycle_status]));
  const attention: Row[] = catalog.projects.map((p) => {
    const pending = p.counts?.pending;
    const lifecycle = life.get(p.project_id);
    if (canContent && pending) return { key: p.project_id, text: p.name, tag: `${pending} awaiting review`, tone: "warn" as const };
    if (lifecycle && lifecycle !== "active") return { key: p.project_id, text: p.name, tag: lifecycle, tone: "warn" as const };
    return { key: p.project_id, text: p.name, tag: "No open items", tone: "ok" as const };
  });
  return (
    <Frame props={props} title="My portfolio" intro="Your portfolios, their projects and the people who work in them." action={{ label: "Add portfolio user", page: "users", requires: "portfolio_users.create" }}>
      <StatGrid
        label={`${props.def.label} figures`}
        stats={[
          { icon: Layers, label: "Assigned portfolios", value: figure(held.has("portfolios.read"), portfolios.length), sub: portfolios.map((x) => x.name).join(" · ") || "None assigned" },
          { icon: FolderTree, label: "Projects", value: figure(!catalogLoading, catalog.projects.length), sub: `${capsFor(props).filter((p) => p.lifecycle_status === "active").length} active` },
          { icon: Users, label: "Portfolio users", value: people.data ? people.data.people : "–", sub: people.data ? `${people.data.invited} invited` : canPeople ? unavailable(people) : "Not available to this role" },
          { icon: ClipboardCheck, label: "Pending actions", value: "–", sub: "Planned; not available yet" },
        ]}
      />
      <Split
        left={
          <Panel title="Portfolio work areas">
            <WorkTiles
              props={props}
              tiles={[
                { page: "users", icon: Users, title: "Portfolio users", text: "People with access to your portfolios." },
                { page: "projects", icon: FolderTree, title: "Projects", text: "Open assigned projects and owners." },
                { page: "actions", icon: ClipboardCheck, title: "Pending actions", text: "Approvals and portfolio actions." },
                { page: "readiness", icon: Gauge, title: "Project readiness", text: "Readiness and quality by project." },
                { page: "assign", icon: UserPlus, title: "Project assignments", text: "Allocate people to projects." },
              ]}
            />
          </Panel>
        }
        right={
          <Panel title="Projects requiring attention" description="Awaiting-review counts need requirement read access.">
            <RowList label="Projects" empty="No projects in your portfolios." rows={attention} />
          </Panel>
        }
      />
    </Frame>
  );
}

/* ----- QCoE Leader / Client / Stakeholder ----- */

export function QcoeDashboard({ props }: { props: DashboardProps }) {
  const { held, catalog, catalogLoading } = props;
  const { want, state } = useTestFigures(props);
  const tf = state.data;
  const canReq = held.has("requirements.read");
  const pending = sumCount(catalog, "pending", catalogLoading);
  const gaps = tf ? tf.criteria - tf.covered : null;
  const attention: Row[] = [];
  if (canReq && typeof pending === "number" && pending > 0) attention.push({ key: "p", text: `${plural(pending, "requirement")} awaiting review`, tag: "Review", tone: "warn" });
  if (tf && tf.scenarios.in_review > 0) attention.push({ key: "s", text: `${plural(tf.scenarios.in_review, "test scenario")} awaiting approval`, tag: "Pending", tone: "warn" });
  if (tf && gaps !== null && gaps > 0) attention.push({ key: "g", text: `${plural(gaps, "acceptance criterion", "acceptance criteria")} without a test case`, tag: "Gap", tone: "bad" });
  return (
    <Frame props={props} title="Quality overview" intro="Requirement readiness, test design and coverage across the projects assigned to you.">
      <StatGrid
        label={`${props.def.label} figures`}
        stats={[
          { icon: FolderTree, label: "Assigned projects", value: figure(!catalogLoading, catalog.projects.length), sub: "Client / stakeholder scope" },
          { icon: FileText, label: "Requirements", value: figure(canReq, sumCount(catalog, "total", catalogLoading)), sub: canReq ? `${typeof pending === "number" ? pending : "–"} awaiting review` : "Not available to this role" },
          { icon: TestTube2, label: "Test scenarios", value: want.scenarios ? (tf ? tf.scenarios.total : "–") : "–", sub: tf ? `${tf.scenarios.in_review} in review` : want.scenarios ? unavailable(state) : "Not available to this role" },
          { icon: ShieldCheck, label: "Criteria with a test case", value: tf ? share(tf.covered, tf.criteria) : "–", sub: tf ? `${tf.covered} of ${tf.criteria} criteria` : want.coverage ? unavailable(state) : "Not available to this role" },
        ]}
      />
      <Split
        left={
          <Panel title="Quality work areas">
            <WorkTiles
              props={props}
              tiles={[
                { page: "readiness", icon: FileText, title: "Requirement readiness", text: "Review readiness and clarifications." },
                { page: "coverage", icon: ShieldCheck, title: "Coverage intelligence", text: "Which criteria have test cases." },
                { page: "trace", icon: GitBranch, title: "Traceability", text: "Requirement to test links." },
                { page: "quality", icon: Gauge, title: "Quality indicators", text: "Indicators by dimension." },
                { page: "ask", icon: MessageSquare, title: "Ask Your Project", text: "Evidence-backed questions." },
              ]}
            />
          </Panel>
        }
        right={
          <Panel title="Needs attention" description="Computed from current records.">
            {state.loading ? <Spinner label="Loading" /> : <RowList label="Needs attention" empty={state.error ? "Some figures are unavailable." : "Nothing needs attention."} rows={attention} />}
          </Panel>
        }
      />
    </Frame>
  );
}

/* ----- Business Analyst ----- */

export function AnalystDashboard({ props }: { props: DashboardProps }) {
  const { held, catalog, catalogLoading } = props;
  const canReq = held.has("requirements.read");
  const f = (key: string) => figure(canReq, sumCount(catalog, key, catalogLoading));
  const pending = sumCount(catalog, "pending", catalogLoading);
  const rejected = sumCount(catalog, "rejected", catalogLoading);
  const rows: Row[] = [];
  if (canReq && typeof pending === "number" && pending > 0) rows.push({ key: "p", text: `${plural(pending, "requirement")} awaiting review`, tag: "Pending", tone: "warn" });
  if (canReq && typeof rejected === "number" && rejected > 0) rows.push({ key: "r", text: `${plural(rejected, "requirement")} rejected, to revise`, tag: "Revise", tone: "bad" });
  return (
    <Frame props={props} title="My workbench" intro="Discovery, requirement authoring and review submission for your projects.">
      <StatGrid
        label={`${props.def.label} figures`}
        stats={[
          { icon: FolderTree, label: "My projects", value: figure(!catalogLoading, catalog.projects.length) },
          { icon: FileText, label: "Requirements", value: f("total") },
          { icon: Inbox, label: "Awaiting review", value: f("pending"), tone: rows.some((r) => r.key === "p") ? "warn" : "" },
          { icon: CheckCircle2, label: "Approved", value: f("approved"), tone: "ok" },
          { icon: Sparkles, label: "Analyses", value: f("analyses") },
        ]}
      />
      <Split
        left={
          <Panel title="Work areas">
            <WorkTiles
              props={props}
              tiles={[
                { page: "intake", icon: Sparkles, title: "Sources and generation", text: "Add sources and generate requirements." },
                { page: "register", icon: FileSearch, title: "Requirements register", text: "Search, review and rewrite." },
                { page: "clar", icon: MessageSquare, title: "Clarifications", text: "Open questions and gaps." },
                { page: "quality", icon: Gauge, title: "Quality and alignment", text: "Scores and what to fix." },
                { page: "submit", icon: ClipboardCheck, title: "Submit for review", text: "Hand work to a reviewer." },
              ]}
            />
          </Panel>
        }
        right={
          <Panel title="Needs your attention" description="Computed from current records.">
            <RowList label="Needs your attention" empty="Nothing needs attention." rows={rows} />
          </Panel>
        }
      />
    </Frame>
  );
}

/* ----- Quality Engineer ----- */

export function EngineerDashboard({ props }: { props: DashboardProps }) {
  const { held, catalog, catalogLoading } = props;
  const { want, state } = useTestFigures(props);
  const tf = state.data;
  const canReq = held.has("requirements.read");
  const drafts = tf ? tf.scenarios.draft + tf.cases.draft : null;
  const returned = tf ? tf.scenarios.rejected + tf.cases.rejected : null;
  const gaps = tf ? tf.criteria - tf.covered : null;
  const rows: Row[] = [];
  if (drafts) rows.push({ key: "d", text: `${plural(drafts, "draft")} not yet submitted`, tag: "Submit", tone: "warn" });
  if (returned) rows.push({ key: "r", text: `${plural(returned, "item")} returned or rejected`, tag: "Revise", tone: "bad" });
  if (gaps) rows.push({ key: "g", text: `${plural(gaps, "criterion", "criteria")} without a test case`, tag: "Gap", tone: "bad" });
  const why = (on: boolean) => (tf ? undefined : on ? unavailable(state) : "Not available to this role");
  return (
    <Frame props={props} title="Test design overview" intro="Test scenarios and cases written from approved requirements, with what is covered.">
      <StatGrid
        label={`${props.def.label} figures`}
        stats={[
          { icon: CheckCircle2, label: "Approved requirements", value: figure(canReq, sumCount(catalog, "approved", catalogLoading)), sub: "Test design starts here" },
          { icon: TestTube2, label: "Scenarios", value: tf && want.scenarios ? tf.scenarios.total : "–", sub: tf ? `${tf.scenarios.draft} draft · ${tf.scenarios.approved} approved` : why(want.scenarios) },
          { icon: ListChecks, label: "Test cases", value: tf && want.cases ? tf.cases.total : "–", sub: tf ? `${tf.cases.draft} draft · ${tf.cases.approved} approved` : why(want.cases) },
          { icon: ShieldCheck, label: "Criteria with a test case", value: tf && want.coverage ? share(tf.covered, tf.criteria) : "–", sub: tf ? `${tf.approvedCovered} with an approved case` : why(want.coverage) },
        ]}
      />
      <Split
        left={
          <Panel title="Test design work">
            <WorkTiles
              props={props}
              tiles={[
                { page: "scenarios", icon: TestTube2, title: "Test scenarios", text: "Write and review scenarios." },
                { page: "cases", icon: ListChecks, title: "Test cases", text: "Steps and expected results." },
                { page: "ac", icon: BookOpenCheck, title: "Acceptance criteria", text: "Map criteria to tests." },
                { page: "coverage", icon: ShieldCheck, title: "Coverage and gaps", text: "What is not yet tested." },
                { page: "trace", icon: GitBranch, title: "Traceability", text: "Requirement to test links." },
                { page: "submit", icon: ClipboardCheck, title: "Submit for review", text: "Send drafts to a reviewer." },
              ]}
            />
          </Panel>
        }
        right={
          <Panel title="Your queue" description="Computed from current test design.">
            {state.loading ? <Spinner label="Loading" /> : <RowList label="Your queue" empty={state.error ? "Some figures are unavailable." : "Nothing is waiting on you."} rows={rows} />}
          </Panel>
        }
      />
      <p className="meta">Writing scenarios and cases with a model is planned and is not available; they are written here by hand.</p>
    </Frame>
  );
}

/* ----- Reviewer ----- */

export function ReviewerDashboard({ props }: { props: DashboardProps }) {
  const { held, catalog, catalogLoading } = props;
  const { want, state } = useTestFigures(props);
  const tf = state.data;
  const canReq = held.has("requirements.read");
  const pending = sumCount(catalog, "pending", catalogLoading);
  const rows: Row[] = [];
  if (canReq && typeof pending === "number" && pending > 0) rows.push({ key: "r", text: `${plural(pending, "requirement")} awaiting your review`, tag: "Review", tone: "warn" });
  if (tf && tf.scenarios.in_review) rows.push({ key: "s", text: `${plural(tf.scenarios.in_review, "test scenario")} in review`, tag: "Review", tone: "warn" });
  if (tf && tf.cases.in_review) rows.push({ key: "c", text: `${plural(tf.cases.in_review, "test case")} in review`, tag: "Review", tone: "warn" });
  const why = (on: boolean) => (tf ? undefined : on ? unavailable(state) : "Not available to this role");
  return (
    <Frame props={props} title="Review overview" intro="What is waiting for your decision. Approval remains a human decision.">
      <StatGrid
        label={`${props.def.label} figures`}
        stats={[
          { icon: Inbox, label: "Requirements awaiting review", value: figure(canReq, pending), tone: typeof pending === "number" && pending > 0 ? "warn" : "" },
          { icon: TestTube2, label: "Scenarios in review", value: tf && want.scenarios ? tf.scenarios.in_review : "–", sub: why(want.scenarios) },
          { icon: ListChecks, label: "Test cases in review", value: tf && want.cases ? tf.cases.in_review : "–", sub: why(want.cases) },
          { icon: CheckCircle2, label: "Approved requirements", value: figure(canReq, sumCount(catalog, "approved", catalogLoading)), tone: "ok" },
        ]}
      />
      <Split
        left={
          <Panel title="Review work">
            <WorkTiles
              props={props}
              tiles={[
                { page: "queue", icon: Inbox, title: "Assigned queue", text: "Requirements waiting for review." },
                { page: "tests", icon: TestTube2, title: "Test artifacts", text: "Scenarios and cases to decide." },
                { page: "compare", icon: GitCompare, title: "Version comparison", text: "Compare versions of a requirement." },
                { page: "history", icon: HistoryIcon, title: "Review history", text: "Past decisions and revisions." },
              ]}
            />
          </Panel>
        }
        right={
          <Panel title="Review queue" description="Computed from current records.">
            {state.loading ? <Spinner label="Loading" /> : <RowList label="Review queue" empty={state.error ? "Some figures are unavailable." : "Nothing is waiting for review."} rows={rows} />}
          </Panel>
        }
      />
    </Frame>
  );
}

/* ----- Project Member ----- */

export function MemberDashboard({ props }: { props: DashboardProps }) {
  const { held, catalog, catalogLoading } = props;
  const { want, state } = useTestFigures(props);
  const tf = state.data;
  const canReq = held.has("requirements.read");
  const why = (on: boolean) => (tf ? undefined : on ? unavailable(state) : "Not available to this role");
  return (
    <Frame props={props} title="Project overview" intro="The projects you belong to and the work you may read.">
      <StatGrid
        label={`${props.def.label} figures`}
        stats={[
          { icon: FolderTree, label: "My projects", value: figure(!catalogLoading, catalog.projects.length) },
          { icon: FileText, label: "Requirements", value: figure(canReq, sumCount(catalog, "total", catalogLoading)), sub: canReq ? "Read-only" : "Not available to this role" },
          { icon: TestTube2, label: "Test scenarios", value: tf && want.scenarios ? tf.scenarios.total : "–", sub: why(want.scenarios) },
          { icon: ListChecks, label: "Test cases", value: tf && want.cases ? tf.cases.total : "–", sub: why(want.cases) },
        ]}
      />
      <Split
        left={
          <Panel title="What you can open">
            <WorkTiles
              props={props}
              tiles={[
                { page: "projects", icon: Boxes, title: "My projects", text: "Projects you belong to." },
                { page: "reqs", icon: FileText, title: "Requirements", text: "Approved requirements you may read." },
                { page: "tests", icon: TestTube2, title: "Test artifacts", text: "Scenarios and cases you may read." },
                { page: "work", icon: Activity, title: "Assigned work", text: "Work assigned to you." },
              ]}
            />
          </Panel>
        }
        right={
          <Panel title="Your access" description="Project members read; they do not change content.">
            <ul className="rows" aria-label="Your access">
              <li><Lock aria-hidden /><span className="grow">Read requirements and test artifacts in your projects</span></li>
              <li><Lock aria-hidden /><span className="grow">Editing, review and approval are done by other roles</span></li>
            </ul>
          </Panel>
        }
      />
    </Frame>
  );
}
