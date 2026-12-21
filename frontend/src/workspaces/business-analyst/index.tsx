import { CirclePlay, CheckCircle2, ClipboardList, FileSearch, GitCompare, LayoutDashboard, MessageCircleQuestion, Send, Sparkles, User, History as HistoryIcon, Gauge } from "lucide-react";
import { AnalystDashboard } from "../../dashboards/roles";
import type { DashboardProps, WorkspaceDef } from "../types";

function Dashboard(props: DashboardProps) {
  return <AnalystDashboard props={props} />;
}

export const businessAnalyst: WorkspaceDef = {
  role: "business_analyst",
  label: "Business Analyst",
  summary: "Source intake, requirement generation, register, scoring, rewriting, clarifications and review submission.",
  icon: FileSearch,
  home: "dash",
  permissions: ["discovery.generate", "requirements.create", "requirements.edit", "requirements.rewrite", "requirements.reevaluate", "requirements.submit_review"],
  Dashboard,
  pages: [
    { key: "dash", label: "My workbench", group: "Discovery", icon: LayoutDashboard, purpose: "Your work across projects.", actions: [] },
    { key: "intake", label: "Sources and generation", group: "Discovery", icon: Sparkles, native: "generate", anyOf: ["discovery.generate", "discovery.create"], purpose: "Add sources and generate requirements.", actions: [{ label: "Generate requirements", requires: "discovery.generate", opens: "intake" }] },
    { key: "history", label: "Analysis history", group: "Discovery", icon: HistoryIcon, native: "history", anyOf: ["discovery.read"], purpose: "Past analyses and their status.", actions: [] },
    { key: "register", label: "Requirements register", group: "Requirements", icon: ClipboardList, native: "review", anyOf: ["requirements.read"], purpose: "Search, review and edit requirements.", actions: [{ label: "Open the register", requires: "requirements.read", opens: "register" }] },
    { key: "approved", label: "Approved requirements", group: "Requirements", icon: CheckCircle2, native: "approved", anyOf: ["requirements.read"], purpose: "Approved requirements.", actions: [] },
    { key: "rejected", label: "Rejected requirements", group: "Requirements", icon: GitCompare, native: "rejected", anyOf: ["requirements.read"], purpose: "Rejected requirements.", actions: [] },
    { key: "clar", label: "Clarifications", group: "Requirements", icon: MessageCircleQuestion, native: "review", anyOf: ["requirements.read"], purpose: "Open questions on requirements, answered inside each requirement.", actions: [] },
    { key: "quality", label: "Quality and alignment", group: "Requirements", icon: Gauge, native: "review", anyOf: ["requirements.read"], purpose: "Quality scores and gaps shown on each requirement.", actions: [] },
    { key: "submit", label: "Submit for review", group: "Review", icon: Send, native: "review", anyOf: ["requirements.submit_review"], purpose: "Submit a requirement for review.", actions: [{ label: "Submit a requirement", requires: "requirements.submit_review", opens: "submit" }] },
    { key: "functional", label: "Functional Testing", group: "Review", icon: CirclePlay, view: { kind: "functional" }, anyOf: ["functional_tests.discover"], purpose: "Test an authorized web application with the AI Functional Testing Agent.", actions: [] },
    { key: "profile", label: "My profile", group: "Account", icon: User, native: "account", purpose: "Your account and sign-in.", actions: [] },
  ],
};
