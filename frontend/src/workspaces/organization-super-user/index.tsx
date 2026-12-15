import {
  Building2, ClipboardList, FolderTree, KeyRound, LayoutDashboard, Network, Plug, ScrollText, ShieldCheck,
  SlidersHorizontal, User, UserCog, Users, Layers,
} from "lucide-react";
import { RoleDashboard } from "../../components/shared/RoleDashboard";
import { projectCount } from "../../components/shared/figures";
import type { DashboardProps, WorkspaceDef } from "../types";

function Dashboard(props: DashboardProps) {
  const { me, catalog, catalogLoading } = props;
  return (
    <RoleDashboard
      props={props}
      title="Organization dashboard"
      description="Organization structure, people, portfolios, integrations and governance."
      tiles={[
        { icon: Layers, label: "Portfolios", value: me.capabilities.portfolios.length },
        { icon: FolderTree, label: "Projects", value: projectCount(catalog, catalogLoading) },
        { icon: Users, label: "Your memberships", value: me.memberships.length },
        { icon: ShieldCheck, label: "Pending access migration", value: me.migration_required ? "Yes" : "No" },
      ]}
    />
  );
}

export const organizationSuperUser: WorkspaceDef = {
  role: "organization_super_user",
  label: "Organization Super User",
  summary: "Full organization control: structure, people, permissions, integrations, audit and governance.",
  icon: Building2,
  home: "dash",
  permissions: ["organization.manage_structure", "organization_users.create", "portfolios.create", "audit.read", "integrations.manage", "settings.manage"],
  Dashboard,
  pages: [
    { key: "dash", label: "Organization dashboard", group: "Overview", icon: LayoutDashboard, native: "control", purpose: "Organization overview.", actions: [{ label: "Create project", requires: "projects.create", opens: "portfolios" }] },
    { key: "structure", label: "Organization structure", group: "Overview", icon: Network, view: { kind: "structure" }, anyOf: ["organization.read", "organization.manage_structure"], purpose: "Customers, business units and portfolios as one hierarchy.", actions: [{ label: "Add business unit", requires: "organization.manage_structure" }, { label: "Archive a node", requires: "organization.manage_structure" }] },
    { key: "customers", label: "Customers and units", group: "Administration", icon: Building2, view: { kind: "structure" }, anyOf: ["organization.manage_structure"], purpose: "Create and edit customers and business units.", actions: [{ label: "Add customer", requires: "organization.manage_structure" }] },
    { key: "users", label: "Users and roles", group: "Administration", icon: Users, view: { kind: "people", family: "organization_users" }, anyOf: ["organization_users.read"], purpose: "Invite people, assign roles and review access.", actions: [{ label: "Invite a user", requires: "organization_users.create" }, { label: "Revoke access", requires: "organization_users.revoke" }] },
    { key: "portfolios", label: "Portfolios and projects", group: "Administration", icon: ClipboardList, native: "projects", anyOf: ["portfolios.read", "projects.read"], purpose: "Portfolios, owners, projects and their lifecycle.", actions: [{ label: "Create portfolio", requires: "portfolios.create" }, { label: "Assign owner", requires: "portfolios.assign_owner" }, { label: "Create project", requires: "projects.create", opens: "portfolios" }] },
    { key: "access", label: "Permissions and access", group: "Administration", icon: KeyRound, view: { kind: "people", family: "organization_users" }, anyOf: ["organization_users.update_permissions"], purpose: "The permission matrix and individual grants.", actions: [{ label: "Change a membership", requires: "organization_users.update_permissions" }] },
    { key: "integrations", label: "Enterprise integrations", group: "Platform", icon: Plug, native: "integrations", anyOf: ["integrations.read", "integrations.manage"], purpose: "Connectors, scope and health.", actions: [{ label: "Configure a connector", requires: "integrations.manage" }] },
    { key: "security", label: "Security and audit", group: "Platform", icon: ScrollText, view: { kind: "audit" }, anyOf: ["audit.read"], purpose: "The append-only audit trail.", actions: [{ label: "Filter and export audit events", requires: "audit.read" }] },
    { key: "governance", label: "Governance settings", group: "Platform", icon: SlidersHorizontal, native: "governance", anyOf: ["settings.manage"], purpose: "AI policy and review rules.", actions: [{ label: "Edit a policy", requires: "settings.manage" }] },
    { key: "settings", label: "AI settings", group: "Platform", icon: UserCog, native: "settings", anyOf: ["settings.manage"], purpose: "Model providers and limits.", actions: [] },
    { key: "profile", label: "My profile", group: "Account", icon: User, native: "account", purpose: "Your account and sign-in.", actions: [] },
  ],
};
