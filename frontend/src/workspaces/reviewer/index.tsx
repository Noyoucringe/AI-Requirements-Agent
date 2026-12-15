import { ClipboardCheck, FileSearch, GitCompare, History as HistoryIcon, Inbox, LayoutDashboard, ScanSearch, TestTube2, User, Stamp } from "lucide-react";
import { RoleDashboard } from "../../components/shared/RoleDashboard";
import { sumCount } from "../../components/shared/figures";
import type { DashboardProps, WorkspaceDef } from "../types";

function Dashboard(props: DashboardProps) {
  const { catalog, catalogLoading, held } = props;
  return (
    <RoleDashboard
      props={props}
      title="Review overview"
      description="Items assigned to you for review, and the decisions you are authorized to make."
      tiles={[
        { icon: Inbox, label: "Awaiting review", value: sumCount(catalog, "pending", catalogLoading) },
        { icon: ClipboardCheck, label: "Approved", value: sumCount(catalog, "approved", catalogLoading) },
        { icon: Stamp, label: "Decision authority", value: held.has("requirements.approve") || held.has("actions.approve") ? "Granted" : "Review only" },
      ]}
    />
  );
}

export const reviewer: WorkspaceDef = {
  role: "reviewer",
  label: "Reviewer",
  summary: "Review queues, evidence, quality assessment, version comparison, comments and authorized decisions.",
  icon: ScanSearch,
  home: "dash",
  permissions: ["requirements.read", "requirements.review", "test_scenarios.review", "test_cases.review", "actions.review"],
  Dashboard,
  pages: [
    { key: "dash", label: "Review overview", group: "Review", icon: LayoutDashboard, purpose: "Your review workload.", actions: [] },
    { key: "queue", label: "Assigned queue", group: "Review", icon: Inbox, native: "review", anyOf: ["requirements.read"], purpose: "Requirements waiting for review.", actions: [{ label: "Open the queue", requires: "requirements.review", opens: "queue" }] },
    { key: "review", label: "Review workspace", group: "Review", icon: FileSearch, native: "review", anyOf: ["requirements.review"], purpose: "Inspect evidence and quality, comment and decide. Decisions need explicit authority.", actions: [{ label: "Approve or reject", requires: "requirements.approve" }, { label: "Request changes", requires: "requirements.request_changes" }] },
    { key: "tests", label: "Test artifacts", group: "Review", icon: TestTube2, view: { kind: "testdesign", panel: "review" }, anyOf: ["test_scenarios.review", "test_cases.review"], purpose: "Test scenarios and cases assigned for review.", actions: [] },
    { key: "compare", label: "Version comparison", group: "Review", icon: GitCompare, anyOf: ["requirements.read"], purpose: "Compare versions of a requirement.", actions: [] },
    { key: "history", label: "Review history", group: "Record", icon: HistoryIcon, native: "history", anyOf: ["requirements.read"], purpose: "Past decisions and analyses.", actions: [] },
    { key: "profile", label: "My profile and authority", group: "Account", icon: User, native: "account", purpose: "Your account and what you may decide.", actions: [] },
  ],
};
