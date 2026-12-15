import { AlertTriangle, BarChart3, ClipboardCheck, FileBarChart, FolderTree, Gauge, Layers, LayoutDashboard, User, UserPlus, Users, Briefcase } from "lucide-react";
import { RoleDashboard } from "../../components/shared/RoleDashboard";
import { projectCount, sumCount } from "../../components/shared/figures";
import type { DashboardProps, WorkspaceDef } from "../types";

function Dashboard(props: DashboardProps) {
  const { me, catalog, catalogLoading } = props;
  return (
    <RoleDashboard
      props={props}
      title="Quality overview"
      description="Your portfolios, their projects and what is waiting for a decision."
      tiles={[
        { icon: Layers, label: "My portfolios", value: me.capabilities.portfolios.length },
        { icon: FolderTree, label: "Assigned projects", value: projectCount(catalog, catalogLoading) },
        { icon: ClipboardCheck, label: "Awaiting review", value: sumCount(catalog, "pending", catalogLoading) },
        { icon: Gauge, label: "Approved requirements", value: sumCount(catalog, "approved", catalogLoading) },
      ]}
    />
  );
}

export const portfolioOwner: WorkspaceDef = {
  role: "portfolio_owner",
  label: "Portfolio Owner",
  summary: "Portfolio overview, project assignments, readiness, risks, pending actions and reports.",
  icon: Layers,
  home: "dash",
  permissions: ["portfolios.read", "portfolios.update", "projects.create", "portfolio_users.create", "actions.approve"],
  Dashboard,
  pages: [
    { key: "dash", label: "Quality overview", group: "Portfolio", icon: LayoutDashboard, purpose: "Overview of your portfolios.", actions: [] },
    { key: "portfolios", label: "My portfolios", group: "Portfolio", icon: Briefcase, anyOf: ["portfolios.read"], purpose: "Your portfolios and their details.", actions: [{ label: "Edit portfolio", requires: "portfolios.update" }] },
    { key: "projects", label: "Assigned projects", group: "Portfolio", icon: FolderTree, native: "projects", anyOf: ["projects.read"], purpose: "Projects in your portfolios.", actions: [{ label: "Create project", requires: "projects.create", opens: "projects" }] },
    { key: "readiness", label: "Project readiness", group: "Portfolio", icon: BarChart3, anyOf: ["quality.read"], purpose: "Readiness by project from requirement and test-design data.", actions: [] },
    { key: "users", label: "Portfolio users", group: "People", icon: Users, view: { kind: "people", family: "portfolio_users" }, anyOf: ["portfolio_users.read"], purpose: "People with roles in your portfolios.", actions: [{ label: "Add a portfolio user", requires: "portfolio_users.create" }] },
    { key: "assign", label: "Project assignments", group: "People", icon: UserPlus, anyOf: ["projects.assign_users"], purpose: "Allocate people to projects.", actions: [{ label: "Assign a project user", requires: "projects.assign_users" }] },
    { key: "actions", label: "Pending actions", group: "Governance", icon: ClipboardCheck, anyOf: ["actions.read"], purpose: "Actions waiting for your decision.", actions: [{ label: "Approve an assigned action", requires: "actions.approve" }] },
    { key: "risks", label: "Quality risks", group: "Governance", icon: AlertTriangle, anyOf: ["quality.read"], purpose: "A register of quality risks with owners.", actions: [] },
    { key: "reports", label: "Portfolio reports", group: "Governance", icon: FileBarChart, anyOf: ["reports.read"], purpose: "Portfolio reports.", actions: [{ label: "Export a report", requires: "reports.export" }] },
    { key: "profile", label: "My profile", group: "Account", icon: User, native: "account", purpose: "Your account and sign-in.", actions: [] },
  ],
};
