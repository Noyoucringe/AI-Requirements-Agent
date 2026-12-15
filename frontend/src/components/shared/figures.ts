import type { Catalog } from "../../Projects";

/** Sum of a per-project count, or a dash when any project's figure is withheld from this caller. */
export function sumCount(catalog: Catalog, key: string, loading = false): number | string {
  if (loading) return "–";
  let sum = 0;
  for (const p of catalog.projects) {
    const v = p.counts?.[key];
    if (v === undefined) return "–";
    sum += v;
  }
  return sum;
}

export const projectCount = (catalog: Catalog, loading = false) => (loading ? "–" : catalog.projects.length);
