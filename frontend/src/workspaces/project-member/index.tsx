import { CirclePlay, Activity, CheckSquare, FileText, FolderTree, LayoutDashboard, Lock, TestTube2, User, Briefcase } from "lucide-react";
import { MemberDashboard } from "../../dashboards/roles";
import type { DashboardProps, WorkspaceDef } from "../types";

function Dashboard(props: DashboardProps) {
  return <MemberDashboard props={props} />;
}

export const projectMember: WorkspaceDef = {
  role: "project_member",
  label: "Project Member",
  summary: "Assigned projects, read-only project information, accessible requirements and test artifacts.",
  icon: Briefcase,
  home: "dash",
  permissions: ["projects.read", "requirements.read", "test_scenarios.read", "test_cases.read"],
  Dashboard,
  pages: [
    { key: "dash", label: "Project overview", group: "Workspace", icon: LayoutDashboard, purpose: "Overview of your projects.", actions: [] },
    { key: "projects", label: "My projects", group: "Workspace", icon: FolderTree, native: "projects", anyOf: ["projects.read"], purpose: "Projects you belong to.", actions: [] },
    { key: "work", label: "Assigned work", group: "Workspace", icon: CheckSquare, anyOf: ["actions.read"], purpose: "Activities assigned to you.", actions: [] },
    { key: "activity", label: "Project activity", group: "Workspace", icon: Activity, anyOf: ["projects.read"], purpose: "Recent changes in your projects.", actions: [] },
    { key: "reqs", label: "Requirements", group: "Project content", icon: FileText, native: "approved", anyOf: ["requirements.read"], purpose: "Requirements you may read. Only Business Analysts edit them.", actions: [] },
    { key: "tests", label: "Test artifacts", group: "Project content", icon: TestTube2, view: { kind: "testdesign", panel: "tests" }, anyOf: ["test_scenarios.read", "test_cases.read"], purpose: "Test scenarios and cases you may read.", actions: [] },
    { key: "functional", label: "Functional Testing", group: "Project content", icon: CirclePlay, view: { kind: "functional" }, anyOf: ["functional_tests.discover"], purpose: "Test an authorized web application with the AI Functional Testing Agent.", actions: [] },
    { key: "profile", label: "Profile & access", group: "Account", icon: User, native: "account", purpose: "Your account, role and access.", actions: [] },
    { key: "pusers", label: "Project users", group: "Account", icon: Lock, locked: "Seeing and managing project users is not part of the Project Member role.", purpose: "", actions: [] },
  ],
};
