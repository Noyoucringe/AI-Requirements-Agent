import type { LucideIcon } from "lucide-react";
import { ChevronRight } from "lucide-react";
import { useEffect, useState } from "react";
import { holdsAny } from "../access/model";
import { isBuilt } from "../access/route";
import type { DashboardProps, PageDef } from "../workspaces/types";

export type Tone = "ok" | "warn" | "bad" | "";
export type Stat = { icon: LucideIcon; label: string; value: string | number; sub?: string; tone?: Tone; onOpen?: () => void };

/** The figure when the active role may read it, otherwise a dash. A withheld figure is never zero. */
export const figure = (allowed: boolean, value: number | string | undefined | null): string | number =>
  allowed && value !== undefined && value !== null ? value : "–";

/** Four to five headline figures. Columns follow the width, so a fifth figure never strands alone. */
export function StatGrid({ stats, label }: { stats: Stat[]; label: string }) {
  return (
    <section className="stat-grid" data-n={stats.length} aria-label={label}>
      {stats.map(({ icon: Icon, label: name, value, sub, tone, onOpen }) => {
        const body = (
          <>
            <span className="stat-l">
              <Icon aria-hidden />
              {name}
            </span>
            <span className={"stat-v tnum" + (value === "–" ? " na" : "")}>{value}</span>
            {sub && <span className="stat-s">{sub}</span>}
          </>
        );
        const cls = "stat" + (tone ? " " + tone : "");
        return onOpen ? (
          <button type="button" className={cls + " stat-link"} key={name} onClick={onOpen} aria-label={`${name}: ${value}. Open`}>
            {body}
          </button>
        ) : (
          <div className={cls} key={name}>
            {body}
          </div>
        );
      })}
    </section>
  );
}

export type TileSpec = { page: string; icon: LucideIcon; title: string; text: string };

const pageOf = (def: DashboardProps["def"], key: string): PageDef | undefined => def.pages.find((p) => p.key === key);

/**
 * Work-area tiles. A tile appears only for a page this role may open, opens that page, and says
 * plainly when the page is planned rather than built.
 */
export function WorkTiles({ props, tiles }: { props: DashboardProps; tiles: TileSpec[] }) {
  const { def, held, go } = props;
  const shown = tiles
    .map((t) => ({ t, p: pageOf(def, t.page) }))
    .filter((x): x is { t: TileSpec; p: PageDef } => !!x.p && !x.p.locked && holdsAny(held, x.p.anyOf));
  if (!shown.length) return <p className="meta">No work areas are available to this role.</p>;
  return (
    <div className="tile-grid">
      {shown.map(({ t, p }) => {
        const Icon = t.icon;
        return (
          <button type="button" className="tile" key={t.page} onClick={() => go(t.page)}>
            <span className="tile-i">
              <Icon aria-hidden />
            </span>
            <span className="tile-b">
              <b>{t.title}</b>
              <span>{t.text}</span>
            </span>
            {isBuilt(p, def) ? <ChevronRight className="tile-go" aria-hidden /> : <span className="soon-tag">Planned</span>}
          </button>
        );
      })}
    </div>
  );
}

export type Row = { key: string; text: React.ReactNode; tag?: string; tone?: Tone };
export function RowList({ rows, empty, label }: { rows: Row[]; empty: string; label: string }) {
  if (!rows.length) return <p className="meta">{empty}</p>;
  return (
    <ul className="rows" aria-label={label}>
      {rows.map((r) => (
        <li key={r.key}>
          <span className="grow">{r.text}</span>
          {r.tag && <span className={"chip " + (r.tone ?? "")}>{r.tag}</span>}
        </li>
      ))}
    </ul>
  );
}

export type Async<T> = { data: T | null; error: string; loading: boolean };

/** Runs a loader when `enabled`; an error is kept so the figure reads as unavailable. */
export function useAsync<T>(loader: () => Promise<T>, enabled: boolean, key: string): Async<T> {
  const [state, setState] = useState<Async<T>>({ data: null, error: "", loading: enabled });
  useEffect(() => {
    if (!enabled) {
      setState({ data: null, error: "", loading: false });
      return;
    }
    let live = true;
    setState((s) => ({ ...s, loading: true, error: "" }));
    loader()
      .then((data) => live && setState({ data, error: "", loading: false }))
      .catch((e: unknown) => live && setState({ data: null, error: e instanceof Error ? e.message : String(e), loading: false }));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, key]);
  return state;
}
