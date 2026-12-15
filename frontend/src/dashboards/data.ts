import { api } from "../api";
import { inProject } from "../scope";

export type Tally = { total: number; draft: number; in_review: number; approved: number; rejected: number };
export type TestFigures = {
  scenarios: Tally;
  cases: Tally;
  requirements: number;
  criteria: number;
  covered: number;
  approvedCovered: number;
};
type Row = { status: string };
const tally = (rows: Row[]): Tally => ({
  total: rows.length,
  draft: rows.filter((r) => r.status === "draft").length,
  in_review: rows.filter((r) => r.status === "in_review").length,
  approved: rows.filter((r) => r.status === "approved").length,
  rejected: rows.filter((r) => r.status === "rejected").length,
});
const add = (a: Tally, b: Tally): Tally => ({
  total: a.total + b.total, draft: a.draft + b.draft, in_review: a.in_review + b.in_review,
  approved: a.approved + b.approved, rejected: a.rejected + b.rejected,
});
const zero: Tally = { total: 0, draft: 0, in_review: 0, approved: 0, rejected: 0 };

/**
 * Test-design figures summed over the given projects. Each part is requested only when the
 * active role holds the matching permission; a request that fails fails the whole figure, so
 * the dashboard shows it as unavailable rather than as a partial number.
 */
export async function loadTestFigures(
  projects: string[],
  want: { scenarios: boolean; cases: boolean; coverage: boolean },
): Promise<TestFigures> {
  const out: TestFigures = { scenarios: zero, cases: zero, requirements: 0, criteria: 0, covered: 0, approvedCovered: 0 };
  await Promise.all(
    projects.map(async (id) => {
      const [s, c, cov] = await Promise.all([
        want.scenarios ? api<Row[]>(inProject("/test-design/scenarios", id)) : [],
        want.cases ? api<Row[]>(inProject("/test-design/cases", id)) : [],
        want.coverage
          ? api<{ requirements: number; criteria: number; covered_by_case: number | null; covered_by_approved_case: number | null }>(
              inProject("/test-design/coverage", id),
            )
          : null,
      ]);
      out.scenarios = add(out.scenarios, tally(s));
      out.cases = add(out.cases, tally(c));
      if (cov) {
        out.requirements += cov.requirements;
        out.criteria += cov.criteria;
        out.covered += Math.round((cov.covered_by_case ?? 0) * cov.criteria);
        out.approvedCovered += Math.round((cov.covered_by_approved_case ?? 0) * cov.criteria);
      }
    }),
  );
  return out;
}

export type PeopleSummary = { people: number; invited: number; revoked: number; byRole: [string, number][] };
type Person = { kind?: string; account_id: string | null; role_label: string; status: string };

/** Counts from the access list the caller is already allowed to read. */
export async function loadPeople(family: "organization_users" | "portfolio_users" | "project_users"): Promise<PeopleSummary> {
  const rows = await api<Person[]>(`/access/users?family=${family}`);
  const invited = rows.filter((r) => r.kind === "invitation").length;
  const members = rows.filter((r) => r.kind !== "invitation");
  const active = members.filter((r) => r.status === "active");
  // One person counts once per role, however many scopes grant it.
  const byRole = new Map<string, Set<string | null>>();
  for (const r of active) byRole.set(r.role_label, (byRole.get(r.role_label) ?? new Set()).add(r.account_id));
  return {
    people: new Set(active.map((r) => r.account_id)).size,
    invited,
    revoked: members.filter((r) => r.status === "revoked").length,
    byRole: [...byRole.entries()].map(([role, who]) => [role, who.size] as [string, number]).sort((a, b) => b[1] - a[1]),
  };
}

export const share = (n: number, d: number) => (d ? `${Math.round((n / d) * 100)}%` : "–");
