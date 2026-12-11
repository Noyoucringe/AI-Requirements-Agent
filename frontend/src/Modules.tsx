import { Lock, Network, Plug, ShieldCheck, Users } from "lucide-react";
import type { Page } from "./api";
import { ModulePreview, PageHeader } from "./ui";

const previews: Partial<Record<Page, Parameters<typeof ModulePreview>[0]>> = {
  org: {
    icon: Network,
    title: "Organization Structure",
    purpose: "Model business units, teams and ownership so projects map to the people responsible for them.",
    scope: [
      "Business units and teams",
      "Project ownership and delivery leads",
      "Team-level requirement and review dashboards",
    ],
    connection: "Projects will be assigned to teams, and review queues filtered by ownership.",
  },
  users: {
    icon: Users,
    title: "Users & Roles",
    purpose: "Invite colleagues and control who can generate, review and approve requirements.",
    scope: [
      "User invitations and deactivation",
      "Roles such as analyst, reviewer and approver",
      "Single sign-on with Microsoft and Google",
    ],
    connection:
      "Approvals will record the reviewer's identity. Today one administrator account is configured on the server.",
  },
  integrations: {
    icon: Plug,
    title: "Enterprise Integrations",
    purpose: "Import sources from delivery tools and publish approved requirements back to them.",
    scope: [
      "Jira and Azure DevOps work items",
      "GitHub and GitLab repositories",
      "Microsoft Teams meeting content",
      "CI/CD and test management tools",
    ],
    connection:
      "Connected systems will appear as sources in AI-Assisted Setup alongside uploaded files.",
  },
  governance: {
    icon: ShieldCheck,
    title: "Governance & AI Policies",
    purpose: "Define which data may be sent to which models and how AI output must be reviewed.",
    scope: [
      "Approved providers and models per data classification",
      "Mandatory review and approval rules",
      "Retention policies for sources and transcripts",
    ],
    connection:
      "Policies will be enforced when an analysis starts and when requirements are approved.",
  },
  security: {
    icon: Lock,
    title: "Security & Audit",
    purpose: "Review sign-ins, configuration changes and requirement decisions in one place.",
    scope: [
      "Sign-in and session history",
      "Configuration change log",
      "Exportable audit trail of review decisions",
    ],
    connection:
      "Each requirement already keeps its own revision history; this module will add a workspace-wide view.",
  },
};

export function Previews({ page }: { page: Page }) {
  const p = previews[page];
  if (!p) return null;
  return (
    <>
      <PageHeader title={p.title} description="Planned capability. Not available in this release." />
      <ModulePreview {...p} />
    </>
  );
}
