import type { ComponentType } from "react";
import type { LucideIcon } from "lucide-react";
import type { AccessMe, RoleId } from "../access/model";
import type { Page } from "../api";
import type { Catalog } from "../Projects";

/** An action a workspace offers. It is enabled only when it is built and the permission is held. */
export type ActionDef = {
  label: string;
  /** Permission needed; the server still enforces it on every request. */
  requires?: string;
  /** The page it opens, once it exists. Absent means the capability is not built yet. */
  opens?: string;
};

export type AdminView =
  | { kind: "people"; family: "organization_users" | "portfolio_users" | "project_users" }
  | { kind: "audit" }
  | { kind: "pending" }
  | { kind: "structure" }
  | { kind: "portfolios" }
  | { kind: "functional" }
  | { kind: "testdesign"; panel: "scenarios" | "cases" | "coverage" | "trace" | "ac" | "submit" | "review" | "tests" };

export type PageDef = {
  key: string;
  label: string;
  group: string;
  icon: LucideIcon;
  /** An existing, working screen this page opens. Absent means the page is not built yet. */
  native?: Page;
  /** A working administration view backed by an existing API, shown in place of a plan. */
  view?: AdminView;
  /** Shown only when at least one of these permissions is held through this role. */
  anyOf?: string[];
  /** Shown disabled with this reason: the page exists in the design but is outside this role. */
  locked?: string;
  title?: string;
  /** What the page is for, shown honestly on a page that is not built yet. */
  purpose: string;
  actions: ActionDef[];
};

export type DashboardProps = {
  def: WorkspaceDef;
  me: AccessMe;
  catalog: Catalog;
  catalogError: string;
  catalogLoading: boolean;
  held: Set<string>;
  go: (key: string) => void;
  /** An account a notification asked the administrator to assign a role to. */
  assignFor?: string;
  clearAssign?: () => void;
};

export type WorkspaceDef = {
  role: RoleId;
  label: string;
  /** One line shown in the workspace switcher and on the dashboard. */
  summary: string;
  icon: LucideIcon;
  home: string;
  pages: PageDef[];
  /** Permissions that define what this workspace may do. Documentation and tests read it. */
  permissions: string[];
  Dashboard: ComponentType<DashboardProps>;
};
