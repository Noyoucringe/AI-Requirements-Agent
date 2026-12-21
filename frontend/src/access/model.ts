import { useCallback, useEffect, useState } from "react";
import { api, errorMessage } from "../api";

export type RoleId =
  | "organization_super_user"
  | "organization_user"
  | "portfolio_owner"
  | "qcoe_leader"
  | "business_analyst"
  | "quality_engineer"
  | "reviewer"
  | "project_member";

export type Membership = {
  membership_id: string;
  role_id: string;
  role_label: string;
  scope_type: "organization" | "portfolio" | "project";
  scope_id: string;
  scope_name?: string | null;
  permissions: string[];
};
export type ProjectCapability = {
  project_id: string;
  name: string;
  portfolio_id: string | null;
  lifecycle_status: string;
  unassigned: boolean;
  permissions: string[];
};
/** Where an account stands. Authentication alone grants nothing: only "active" opens a workspace. */
export type AccessState =
  | "pending_role"
  | "awaiting_assignment"
  | "active"
  | "revoked"
  | "suspended"
  | "inconsistent";
export type PortfolioCapability = { portfolio_id: string; name: string; status: string; permissions: string[] };

/** The answer of GET /api/access/me. Every field is the server's; nothing here grants access. */
export type AccessMe = {
  account: { account_id: string | null; email?: string | null; name: string; status?: string };
  organization: { organization_id: string; name: string };
  trusted: string | null;
  pending_access: boolean;
  migration_required: boolean;
  /** Optional parts this server runs. Absent from an older server. */
  features?: { functional_tests?: boolean };
  /** The server's own reading of the account. Absent only from an older server. */
  access?: { state: AccessState; message: string };
  memberships: Membership[];
  personas: string[];
  workspaces: { role_id: string; label: string }[];
  workspace_role: string | null;
  capabilities: {
    organization: string[];
    portfolios: PortfolioCapability[];
    projects: ProjectCapability[];
  };
};

/** Permissions the person holds through memberships of one role: the workspace's permissions. */
export function permissionsOf(me: AccessMe | null, role: string): Set<string> {
  const held = new Set<string>();
  for (const m of me?.memberships ?? []) if (m.role_id === role) for (const p of m.permissions) held.add(p);
  // A permission for a part this server does not run must not offer a page that cannot work.
  if (!me?.features?.functional_tests) {
    for (const p of [...held]) if (p.startsWith("functional_tests.")) held.delete(p);
  } else if ((me?.memberships ?? []).some((m) => m.role_id === role)) {
    // Every role can find Functional Testing when the server runs it. This only shows the entry: what a person may do
    // there, including asking for access, is decided by the server on every request.
    held.add("functional_tests.discover");
  }
  return held;
}

export function scopesOf(me: AccessMe | null, role: string): Membership[] {
  return (me?.memberships ?? []).filter((m) => m.role_id === role);
}

/** True when the set holds at least one of the listed permissions, or the list is empty. */
export function holdsAny(held: Set<string>, anyOf?: string[]) {
  return !anyOf?.length || anyOf.some((p) => held.has(p));
}

/**
 * Whether a screen may offer an action. Offering is a courtesy only: the server checks every
 * request again, so a refusal should never be the first sign that an action is not the person's.
 */
export type Can = (permission: string) => boolean;

/** For a screen no workspace limits (local mode): everything is offered and the server decides. */
export const canAnything: Can = () => true;

/** Offers an action only when the person's role holds its permission. `limited` is false outside a workspace. */
export const canOffer =
  (held: Set<string>, limited: boolean): Can =>
  (permission) =>
    !limited || held.has(permission);

/**
 * Where the signed-in person may create a project, read from the same answer as everything else
 * (GET /api/access/me). The server needs projects.create where the project will sit: in a
 * portfolio, or, for the few who hold it across the organization, in no portfolio at all.
 */
export type ProjectHomes = {
  /** Portfolios whose permissions for this person include projects.create. */
  portfolios: { portfolio_id: string; name: string }[];
  /** True when projects.create is held at organization scope: an unassigned project is allowed. */
  unassigned: boolean;
};

/** For a screen without that answer (local mode): the form is as it always was and the server decides. */
export const anyHome: ProjectHomes = { portfolios: [], unassigned: true };

/** The portfolios offered to a New project form, and whether it may also stay unassigned. */
export function projectHomes(me: AccessMe | null): ProjectHomes {
  if (!me) return anyHome;
  return {
    portfolios: me.capabilities.portfolios
      .filter((p) => p.permissions.includes("projects.create"))
      .map(({ portfolio_id, name }) => ({ portfolio_id, name })),
    unassigned: me.capabilities.organization.includes("projects.create"),
  };
}

export function useAccessMe() {
  const [me, setMe] = useState<AccessMe | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const load = useCallback(() => {
    setLoading(true);
    api<AccessMe>("/access/me")
      .then((x) => {
        setMe(x);
        setError("");
      })
      .catch((e) => {
        setMe(null);
        setError(errorMessage(e));
      })
      .finally(() => setLoading(false));
  }, []);
  useEffect(load, [load]);
  return { me, error, loading, reload: load, apply: setMe };
}

/**
 * Projects a workspace speaks for: those covered by a membership of that role, directly,
 * through its portfolio, or through the organization. A project reached only through another
 * role is not part of this workspace's figures.
 */
export function projectIdsForRole(me: AccessMe | null, role: string): Set<string> {
  const ids = new Set<string>();
  const scopes = scopesOf(me, role);
  for (const p of me?.capabilities.projects ?? []) {
    if (
      scopes.some(
        (m) =>
          m.scope_type === "organization" ||
          (m.scope_type === "project" && m.scope_id === p.project_id) ||
          (m.scope_type === "portfolio" && m.scope_id === p.portfolio_id),
      )
    )
      ids.add(p.project_id);
  }
  return ids;
}

/** Portfolios a workspace speaks for: all of them for an organization-wide role, else those named. */
export function portfoliosForRole(me: AccessMe | null, role: string): PortfolioCapability[] {
  const scopes = scopesOf(me, role);
  if (scopes.some((m) => m.scope_type === "organization")) return me?.capabilities.portfolios ?? [];
  return (me?.capabilities.portfolios ?? []).filter((p) =>
    scopes.some((m) => m.scope_type === "portfolio" && m.scope_id === p.portfolio_id),
  );
}
