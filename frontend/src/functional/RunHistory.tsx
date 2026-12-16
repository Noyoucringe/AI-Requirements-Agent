import { Fragment, useState } from "react";
import { History } from "lucide-react";
import { date } from "../api";
import { Empty, Panel, Spinner, Status } from "../ui";
import { BLOCKED_REASONS, DECISION, tone, type HistoryEntry } from "./model";

const FILTERS = ["all", "passed", "failed", "blocked", "cancelled"] as const;
const label = (value: string) => value[0].toUpperCase() + value.slice(1);

export function RunHistory({ entries, selected, onOpen }: { entries: HistoryEntry[] | null; selected?: string; onOpen: (runId: string) => void }) {
  const [filter, setFilter] = useState<(typeof FILTERS)[number]>("all");
  const [explained, setExplained] = useState("");
  const shown = (entries ?? []).filter((e) => filter === "all" || e.status === filter);
  return (
    <Panel
      title="Test execution history"
      icon={History}
      id="ft-history"
      bodyClass="panel-b flush"
      actions={
        <div className="seg" role="group" aria-label="Filter by status" style={{ flexWrap: "wrap" }}>
          {FILTERS.map((value) => (
            <button key={value} className={filter === value ? "on" : ""} aria-pressed={filter === value} onClick={() => setFilter(value)}>
              {label(value)}
            </button>
          ))}
        </div>
      }
    >
      {entries === null ? (
        <Spinner label="Loading history" />
      ) : shown.length === 0 ? (
        <Empty title={filter === "all" ? "No tests yet" : `No ${filter} tests`}>A test appears here once a plan is run or refused.</Empty>
      ) : (
        <div className="tbl-wrap">
          <table className="tbl">
            <caption className="sr-only">Test execution history</caption>
            <thead>
              <tr>
                <th>Requested</th>
                <th>Test</th>
                <th>Project</th>
                <th>By</th>
                <th>Status</th>
                <th>Review</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((entry) => (
                <Fragment key={entry.id}>
                  <tr className={selected === entry.id ? "sel" : undefined}>
                    <td className="nowrap">
                      <button
                        className="rowlink"
                        onClick={() => (entry.kind === "run" ? onOpen(entry.id) : setExplained(explained === entry.id ? "" : entry.id))}
                        aria-expanded={entry.kind === "plan" ? explained === entry.id : undefined}
                      >
                        {date(entry.requested_at)}
                      </button>
                    </td>
                    <td>
                      <b>{entry.title}</b>
                      {entry.instruction && <div className="meta">{entry.instruction}</div>}
                    </td>
                    <td>{entry.project_name ?? "Whole organization"}</td>
                    <td>{entry.requested_by}</td>
                    <td>
                      <Status value={entry.status} tone={tone(entry.status)} />
                    </td>
                    <td>{entry.review ? <Status value={DECISION[entry.review.decision][1]} tone={DECISION[entry.review.decision][0]} /> : "–"}</td>
                  </tr>
                  {entry.kind === "plan" && explained === entry.id && (
                    <tr>
                      <td colSpan={6}>
                        <b>{BLOCKED_REASONS[entry.blocked?.reason ?? ""] ?? "Blocked"}.</b> {entry.summary} {entry.blocked?.question}
                        {!!entry.blocked?.unsupported.length && <div className="meta">Not covered: {entry.blocked.unsupported.join("; ")}</div>}
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
