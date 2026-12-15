import { AlertTriangle, BarChart3, ClipboardCheck, FileBarChart, FolderTree, Gauge, GitBranch, LayoutDashboard, Lock, MessageSquare, ShieldCheck, User, Eye } from "lucide-react";
import { RoleDashboard } from "../../components/shared/RoleDashboard";
import { projectCount, sumCount } from "../../components/shared/figures";
import type { DashboardProps, WorkspaceDef } from "../types";

function Dashboard(props: DashboardProps) {
  const { catalog, catalogLoading } = props;
  return (
    <RoleDashboard
      props={props}
      title="Project overview"
      description="Quality insight for the projects assigned to you. Read and review only."
      tiles={[
        { icon: FolderTree, label: "Assigned projects", value: projectCount(catalog, catalogLoading) },
        { icon: Gauge, label: "Requirements", value: sumCount(catalog, "total", catalogLoading) },
        { icon: ClipboardCheck, label: "Awaiting review", value: sumCount(catalog, "pending", catalogLoading) },
        { icon: ShieldCheck, label: "Approved", value: sumCount(catalog, "approved", catalogLoading) },
      ]}
    />
  );
}

export const qcoeLeader: WorkspaceDef = {
  role: "qcoe_leader",
  label: "QCoE Leader",
  summary: "Quality insight for assigned projects: readiness, coverage, traceability, reports and Ask Your Project.",
  icon: Eye,
  home: "dash",
  permissions: ["requirements.read", "requirements.review", "quality.read", "coverage.read", "traceability.read", "project_ask.use", "reports.read"],
  Dashboard,
  pages: [
    { key: "dash", label: "Project overview", group: "Quality intelligence", icon: LayoutDashboard, purpose: "Overview of your assigned projects.", actions: [] },
    { key: "readiness", label: "Requirement readiness", group: "Quality intelligence", icon: BarChart3, native: "approved", anyOf: ["requirements.read"], purpose: "Requirement readiness and clarification state.", actions: [{ label: "Open approved requirements", requires: "requirements.read", opens: "readiness" }] },
    { key: "quality", label: "Quality indicators", group: "Quality intelligence", icon: Gauge, anyOf: ["quality.read"], purpose: "Quality indicators by dimension.", actions: [] },
    { key: "coverage", label: "Coverage intelligence", group: "Quality intelligence", icon: ShieldCheck, view: { kind: "testdesign", panel: "coverage" }, anyOf: ["coverage.read"], purpose: "Coverage of expected behaviour by test design.", actions: [] },
    { key: "trace", label: "Traceability", group: "Quality intelligence", icon: GitBranch, view: { kind: "testdesign", panel: "trace" }, anyOf: ["traceability.read"], purpose: "Requirement to test traceability.", actions: [] },
    { key: "approvals", label: "Pending approvals", group: "Governance", icon: ClipboardCheck, anyOf: ["actions.read"], purpose: "Items awaiting review. Decisions rest with the Portfolio Owner or the assigned approver.", actions: [{ label: "Review an item", requires: "actions.review" }] },
    { key: "reports", label: "Quality reports", group: "Governance", icon: FileBarChart, anyOf: ["reports.read"], purpose: "Quality reports.", actions: [{ label: "Export a report", requires: "reports.export" }] },
    { key: "ask", label: "Ask Your Project", group: "Governance", icon: MessageSquare, anyOf: ["project_ask.use"], purpose: "Evidence-backed questions about your projects.", actions: [{ label: "Ask a question", requires: "project_ask.use" }] },
    { key: "risks", label: "Risks and recommendations", group: "Governance", icon: AlertTriangle, anyOf: ["quality.read"], purpose: "Risks with recommended next steps. The register is maintained by the Portfolio Owner.", actions: [] },
    { key: "profile", label: "My profile", group: "Account", icon: User, native: "account", purpose: "Your account and sign-in.", actions: [] },
    { key: "users", label: "User administration", group: "Account", icon: Lock, locked: "Administering people is not part of the QCoE Leader role.", purpose: "", actions: [] },
  ],
};
