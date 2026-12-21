import {
  Building2, CheckCircle2, CirclePlay, ClipboardList, FileCheck2, FileSearch, GitBranch, GitCompare, History as HistoryIcon, Layers,
  LayoutDashboard, ListChecks, Network, ScrollText, ShieldCheck, Sparkles, TestTube2, User, UserCheck, UserCog, Users,
} from "lucide-react";
import { OrganizationControlCenter } from "../../dashboards/roles";
import type { DashboardProps, WorkspaceDef } from "../types";

function Dashboard(props: DashboardProps) {
  return <OrganizationControlCenter props={props} delegated={false} />;
}

/**
 * The Organization Super User holds every permission: it administers the organization and can do
 * everything any other role can do. Every page below is built and opens a working screen; pages
 * that are only planned are not listed, so nothing here is a dead end. Other roles are unchanged.
 */
export const organizationSuperUser: WorkspaceDef = {
  role: "organization_super_user",
  label: "Organization Super User",
  summary: "Full organization control, plus everything every other role can do.",
  icon: Building2,
  home: "dash",
  permissions: ["organization.manage_structure", "organization_users.create", "portfolios.create", "audit.read", "settings.manage", "requirements.approve"],
  Dashboard,
  pages: [
    { key: "dash", label: "Control Center", group: "Overview", icon: LayoutDashboard, purpose: "Organization overview.", actions: [] },
    { key: "structure", label: "Organization structure", group: "Overview", icon: Network, view: { kind: "structure" }, anyOf: ["organization.read", "organization.manage_structure"], purpose: "Customers, business units and portfolios as one hierarchy.", actions: [] },
    { key: "board", label: "Portfolio board", group: "Administration", icon: Layers, view: { kind: "portfolios" }, anyOf: ["portfolios.read"], purpose: "Create portfolios and move projects into them.", actions: [] },
    { key: "pending", label: "Pending users", group: "Administration", icon: UserCheck, view: { kind: "pending" }, anyOf: ["organization_users.create"], purpose: "New sign-ins waiting for a role.", actions: [] },
    { key: "users", label: "Users and roles", group: "Administration", icon: Users, view: { kind: "people", family: "organization_users" }, anyOf: ["organization_users.read"], purpose: "Invite people, assign roles, change permissions and review access.", actions: [] },
    { key: "portfolios", label: "Portfolios and projects", group: "Administration", icon: ClipboardList, native: "projects", anyOf: ["portfolios.read", "projects.read"], purpose: "Portfolios, owners, projects and their lifecycle.", actions: [] },
    { key: "security", label: "Security and audit", group: "Administration", icon: ScrollText, view: { kind: "audit" }, anyOf: ["audit.read"], purpose: "The append-only audit trail.", actions: [] },
    { key: "settings", label: "AI settings", group: "Administration", icon: UserCog, native: "settings", anyOf: ["settings.manage"], purpose: "Model providers and limits.", actions: [] },
    { key: "intake", label: "Sources and generation", group: "Requirements", icon: Sparkles, native: "generate", anyOf: ["discovery.generate", "discovery.create"], purpose: "Add sources and generate requirements.", actions: [] },
    { key: "history", label: "Analysis history", group: "Requirements", icon: HistoryIcon, native: "history", anyOf: ["discovery.read"], purpose: "Past analyses and their status.", actions: [] },
    { key: "register", label: "Requirements register", group: "Requirements", icon: FileSearch, native: "review", anyOf: ["requirements.read"], purpose: "Search, review, rewrite, approve and reject requirements.", actions: [] },
    { key: "approved", label: "Approved requirements", group: "Requirements", icon: CheckCircle2, native: "approved", anyOf: ["requirements.read"], purpose: "Approved requirements.", actions: [] },
    { key: "rejected", label: "Rejected requirements", group: "Requirements", icon: GitCompare, native: "rejected", anyOf: ["requirements.read"], purpose: "Rejected requirements.", actions: [] },
    { key: "scenarios", label: "Test scenarios", group: "Test design", icon: TestTube2, view: { kind: "testdesign", panel: "scenarios" }, anyOf: ["test_scenarios.read"], purpose: "Generate, edit and review test scenarios.", actions: [] },
    { key: "cases", label: "Test cases", group: "Test design", icon: ListChecks, view: { kind: "testdesign", panel: "cases" }, anyOf: ["test_cases.read"], purpose: "Generate and maintain test cases.", actions: [] },
    { key: "ac", label: "Acceptance criteria", group: "Test design", icon: FileCheck2, view: { kind: "testdesign", panel: "ac" }, anyOf: ["requirements.read"], purpose: "Map acceptance criteria to scenarios.", actions: [] },
    { key: "coverage", label: "Coverage and gaps", group: "Test design", icon: ShieldCheck, view: { kind: "testdesign", panel: "coverage" }, anyOf: ["coverage.read"], purpose: "Coverage against expected behaviour.", actions: [] },
    { key: "trace", label: "Traceability", group: "Test design", icon: GitBranch, view: { kind: "testdesign", panel: "trace" }, anyOf: ["traceability.read"], purpose: "Requirement to test traceability.", actions: [] },
    { key: "functional", label: "Functional Testing", group: "Test design", icon: CirclePlay, view: { kind: "functional" }, anyOf: ["functional_tests.discover"], purpose: "Test an authorized web application with the AI Functional Testing Agent.", actions: [] },
    { key: "testreview", label: "Test review", group: "Test design", icon: TestTube2, view: { kind: "testdesign", panel: "review" }, anyOf: ["test_scenarios.review", "test_cases.review"], purpose: "Review and decide on test scenarios and cases.", actions: [] },
    { key: "profile", label: "My profile", group: "Account", icon: User, native: "account", purpose: "Your account and sign-in.", actions: [] },
  ],
};
