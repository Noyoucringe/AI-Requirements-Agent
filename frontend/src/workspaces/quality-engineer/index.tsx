import { CheckCircle2, FlaskConical, GitBranch, LayoutDashboard, ListChecks, Send, ShieldCheck, TestTube2, User, FolderTree, FileCheck2 } from "lucide-react";
import { RoleDashboard } from "../../components/shared/RoleDashboard";
import { projectCount, sumCount } from "../../components/shared/figures";
import type { DashboardProps, WorkspaceDef } from "../types";

function Dashboard(props: DashboardProps) {
  const { catalog, catalogLoading } = props;
  return (
    <RoleDashboard
      props={props}
      title="Test design overview"
      description="Approved requirements, scenarios, test cases, coverage and traceability."
      tiles={[
        { icon: FolderTree, label: "My projects", value: projectCount(catalog, catalogLoading) },
        { icon: CheckCircle2, label: "Approved requirements", value: sumCount(catalog, "approved", catalogLoading) },
        { icon: TestTube2, label: "Scenarios", value: "–", note: "Test design is not built yet" },
        { icon: ListChecks, label: "Test cases", value: "–", note: "Test design is not built yet" },
      ]}
    />
  );
}

export const qualityEngineer: WorkspaceDef = {
  role: "quality_engineer",
  label: "Quality Engineer",
  summary: "Test design from approved requirements: scenarios, cases, acceptance-criteria mapping, coverage, traceability.",
  icon: FlaskConical,
  home: "dash",
  permissions: ["requirements.read", "test_scenarios.generate", "test_cases.generate", "coverage.read", "traceability.read"],
  Dashboard,
  pages: [
    { key: "dash", label: "Test design overview", group: "Test design", icon: LayoutDashboard, purpose: "Overview of your test-design work.", actions: [] },
    { key: "reqs", label: "Approved requirements", group: "Test design", icon: CheckCircle2, native: "approved", anyOf: ["requirements.read"], purpose: "Approved requirements you design tests from.", actions: [] },
    { key: "scenarios", label: "Test scenarios", group: "Test design", icon: TestTube2, view: { kind: "testdesign", panel: "scenarios" }, anyOf: ["test_scenarios.read"], purpose: "Generate, edit and review test scenarios.", actions: [{ label: "Generate scenarios", requires: "test_scenarios.generate" }, { label: "Edit a scenario", requires: "test_scenarios.edit" }] },
    { key: "cases", label: "Test cases", group: "Test design", icon: ListChecks, view: { kind: "testdesign", panel: "cases" }, anyOf: ["test_cases.read"], purpose: "Generate and maintain test cases.", actions: [{ label: "Generate test cases", requires: "test_cases.generate" }, { label: "Edit a test case", requires: "test_cases.edit" }] },
    { key: "ac", label: "Acceptance criteria", group: "Test design", icon: FileCheck2, view: { kind: "testdesign", panel: "ac" }, anyOf: ["requirements.read"], purpose: "Map acceptance criteria to scenarios.", actions: [] },
    { key: "coverage", label: "Coverage and gaps", group: "Coverage", icon: ShieldCheck, view: { kind: "testdesign", panel: "coverage" }, anyOf: ["coverage.read"], purpose: "Coverage against expected behaviour.", actions: [{ label: "Evaluate coverage", requires: "coverage.evaluate" }] },
    { key: "trace", label: "Traceability", group: "Coverage", icon: GitBranch, view: { kind: "testdesign", panel: "trace" }, anyOf: ["traceability.read"], purpose: "Requirement to test traceability.", actions: [] },
    { key: "submit", label: "Submit for review", group: "Review", icon: Send, view: { kind: "testdesign", panel: "submit" }, anyOf: ["test_scenarios.read"], purpose: "Submit test design for review.", actions: [] },
    { key: "profile", label: "My profile", group: "Account", icon: User, native: "account", purpose: "Your account and sign-in.", actions: [] },
  ],
};
