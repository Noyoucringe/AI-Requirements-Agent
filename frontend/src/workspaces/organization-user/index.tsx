import { ClipboardList, FolderTree, LayoutDashboard, Lock, Plug, ScrollText, User, UserPlus, Users, Briefcase, Layers } from "lucide-react";
import { RoleDashboard } from "../../components/shared/RoleDashboard";
import { projectCount } from "../../components/shared/figures";
import type { DashboardProps, WorkspaceDef } from "../types";

function Dashboard(props: DashboardProps) {
  const { me, catalog, catalogLoading } = props;
  return (
    <RoleDashboard
      props={props}
      title="Delegated overview"
      description="Administration within the portfolios and projects delegated to you."
      tiles={[
        { icon: Layers, label: "Portfolios in scope", value: me.capabilities.portfolios.length },
        { icon: FolderTree, label: "Projects in scope", value: projectCount(catalog, catalogLoading) },
        { icon: Users, label: "Delegations", value: me.memberships.filter((m) => m.role_id === "organization_user").length },
      ]}
    />
  );
}

export const organizationUser: WorkspaceDef = {
  role: "organization_user",
  label: "Organization User",
  summary: "Delegated administration inside assigned portfolios and projects.",
  icon: Briefcase,
  home: "dash",
  permissions: ["portfolio_users.create", "project_users.create", "projects.update", "projects.activate", "audit.read"],
  Dashboard,
  pages: [
    { key: "dash", label: "Delegated overview", group: "Delegated scope", icon: LayoutDashboard, purpose: "Overview of your delegated scope.", actions: [] },
    { key: "projects", label: "Assigned projects", group: "Delegated scope", icon: FolderTree, native: "projects", anyOf: ["projects.read"], purpose: "Projects in your scope.", actions: [{ label: "Edit project", requires: "projects.update", opens: "projects" }, { label: "Activate project", requires: "projects.activate", opens: "projects" }] },
    { key: "pusers", label: "Portfolio users", group: "Delegated scope", icon: Users, view: { kind: "people", family: "portfolio_users" }, anyOf: ["portfolio_users.read"], purpose: "People holding portfolio roles in your scope.", actions: [{ label: "Add a portfolio user", requires: "portfolio_users.create" }, { label: "Change permissions", requires: "portfolio_users.update_permissions" }] },
    { key: "prusers", label: "Project users", group: "Delegated scope", icon: UserPlus, view: { kind: "people", family: "project_users" }, anyOf: ["project_users.read"], purpose: "People holding project roles in your scope.", actions: [{ label: "Add a project user", requires: "project_users.create" }] },
    { key: "delegation", label: "Access requests", group: "Delegated scope", icon: ClipboardList, anyOf: ["project_users.read", "portfolio_users.read"], purpose: "Requests to widen or narrow access.", actions: [{ label: "Request an escalation to the Super User" }] },
    { key: "orgusers", label: "Organization users", group: "Organization (view only)", icon: Users, view: { kind: "people", family: "organization_users" }, anyOf: ["organization_users.read"], purpose: "View organization users. Managing them is a Super User action.", actions: [] },
    { key: "integrations", label: "Authorized integrations", group: "Organization (view only)", icon: Plug, native: "integrations", anyOf: ["integrations.read"], purpose: "View connectors. Configuring them is a Super User action.", actions: [] },
    { key: "audit", label: "Scoped audit trail", group: "Organization (view only)", icon: ScrollText, view: { kind: "audit" }, anyOf: ["audit.read"], purpose: "Audit events inside your scope.", actions: [] },
    { key: "structure", label: "Organization structure", group: "Not in your delegation", icon: Lock, locked: "Organization structure is managed by the Super User.", purpose: "", actions: [] },
    { key: "governance", label: "Governance settings", group: "Not in your delegation", icon: Lock, locked: "Governance settings are managed by the Super User.", purpose: "", actions: [] },
    { key: "profile", label: "My profile", group: "Account", icon: User, native: "account", purpose: "Your account and sign-in.", actions: [] },
  ],
};
