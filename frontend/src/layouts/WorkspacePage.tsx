import { AccessPeople } from "../admin/AccessPeople";
import { AuditTrail } from "../admin/AuditTrail";
import { PendingUsers } from "../admin/PendingUsers";
import { OrganizationStructure } from "../admin/OrganizationStructure";
import { PortfolioBoard } from "../admin/PortfolioBoard";
import { TestDesign } from "../testdesign/TestDesign";
import { FunctionalWorkspace } from "../functional/FunctionalWorkspace";
import { LockedPage, PlannedPage } from "../components/shared/PlannedPage";
import type { DashboardProps, PageDef, WorkspaceDef } from "../workspaces/types";

/** The body for a workspace page that has no existing screen: its dashboard, a lock, or a plan. */
export function WorkspacePage({
  def,
  page,
  held,
  dashboard,
}: {
  def: WorkspaceDef;
  page: PageDef;
  held: Set<string>;
  dashboard: Omit<DashboardProps, "def" | "held">;
}) {
  if (page.locked) return <LockedPage page={page} />;
  if (page.key === def.home) {
    const Dashboard = def.Dashboard;
    return <Dashboard def={def} held={held} {...dashboard} />;
  }
  const v = page.view;
  if (v?.kind === "people")
    return <AccessPeople family={v.family} me={dashboard.me} title={page.title ?? page.label} description={page.purpose} />;
  if (v?.kind === "pending")
    return (
      <PendingUsers
        me={dashboard.me}
        assignFor={dashboard.assignFor}
        clearAssign={dashboard.clearAssign}
        openStructure={() => dashboard.go("portfolios")}
      />
    );
  if (v?.kind === "audit") return <AuditTrail title={page.title ?? page.label} description={page.purpose} />;
  if (v?.kind === "structure") return <OrganizationStructure title={page.title ?? page.label} />;
  if (v?.kind === "portfolios") return <PortfolioBoard title={page.title ?? page.label} />;
  if (v?.kind === "testdesign") return <TestDesign me={dashboard.me} panel={v.panel} held={held} />;
  if (v?.kind === "functional") return <FunctionalWorkspace me={dashboard.me} held={held} catalog={dashboard.catalog} />;
  return <PlannedPage page={page} held={held} role={def.label} />;
}
