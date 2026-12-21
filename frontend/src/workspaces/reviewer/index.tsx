import { CirclePlay, FileSearch, GitCompare, History as HistoryIcon, Inbox, LayoutDashboard, ScanSearch, TestTube2, User } from "lucide-react";
import { ReviewerDashboard } from "../../dashboards/roles";
import type { DashboardProps, WorkspaceDef } from "../types";

function Dashboard(props: DashboardProps) {
  return <ReviewerDashboard props={props} />;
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
    { key: "functional", label: "Functional Testing", group: "Review", icon: CirclePlay, view: { kind: "functional" }, anyOf: ["functional_tests.discover"], purpose: "Test an authorized web application with the AI Functional Testing Agent.", actions: [] },
    { key: "profile", label: "My profile and authority", group: "Account", icon: User, native: "account", purpose: "Your account and what you may decide.", actions: [] },
  ],
};
