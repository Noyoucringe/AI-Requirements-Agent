import { holdsAny, permissionsOf, type AccessMe } from "./model";
import { WORKSPACES, workspaceFor } from "../workspaces/registry";
import type { PageDef, WorkspaceDef } from "../workspaces/types";

export type Route = { role: string; page: string };
export type Resolved = Route & {
  def: WorkspaceDef;
  /** Why the requested address was not used, or empty. */
  denied: "" | "workspace" | "page";
};

/** `#/business_analyst/register` becomes a route; anything else is no route. */
export function parseHash(hash: string): Route | null {
  const m = /^#\/([a-z_]+)\/([a-z0-9_-]+)$/.exec(hash);
  return m ? { role: m[1], page: m[2] } : null;
}
export const toHash = (r: Route) => `#/${r.role}/${r.page}`;

/** Workspaces the person may open: the supported roles they hold an active membership for. */
export function authorizedWorkspaces(me: AccessMe | null): WorkspaceDef[] {
  const held = new Set((me?.workspaces ?? []).map((w) => w.role_id));
  return WORKSPACES.filter((w) => held.has(w.role));
}

/** Existing screens that are only a preview of a planned module, so they never count as built. */
const PREVIEW_NATIVES = new Set(["org", "users", "integrations", "governance", "security"]);

/** True when a page opens a working screen or view, or is the workspace's own dashboard. */
export function isBuilt(page: PageDef, def: WorkspaceDef) {
  return page.key === def.home || !!page.view || (!!page.native && !PREVIEW_NATIVES.has(page.native));
}

/** A page may be opened when it is not locked and at least one of its permissions is held. */
export function pageAllowed(page: PageDef, held: Set<string>) {
  return !page.locked && holdsAny(held, page.anyOf);
}

export function visiblePages(def: WorkspaceDef, held: Set<string>): PageDef[] {
  return def.pages.filter((p) => p.locked || holdsAny(held, p.anyOf));
}

/**
 * Decide where to land. The address is only a request: an unauthorized workspace or page falls
 * back to the person's own workspace home, and the caller is told why. Nothing is granted by a
 * role named in the address.
 */
export function resolveRoute(me: AccessMe, requested: Route | null): Resolved | null {
  const allowed = authorizedWorkspaces(me);
  if (!allowed.length) return null;
  const preferred = workspaceFor(me.workspace_role);
  const fallback = preferred && allowed.includes(preferred) ? preferred : allowed[0];
  let def = fallback;
  let denied: Resolved["denied"] = "";
  if (requested) {
    const asked = allowed.find((w) => w.role === requested.role);
    if (asked) def = asked;
    else denied = "workspace";
  }
  const held = permissionsOf(me, def.role);
  const asked = requested && def.role === requested.role ? requested.page : def.home;
  const page = def.pages.find((p) => p.key === asked);
  if (page && pageAllowed(page, held)) return { role: def.role, page: page.key, def, denied };
  if (requested && denied === "") denied = "page";
  return { role: def.role, page: def.home, def, denied: requested ? denied || "page" : "" };
}
