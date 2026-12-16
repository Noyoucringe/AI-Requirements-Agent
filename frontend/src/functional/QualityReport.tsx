import { Ban, CircleCheck, CircleSlash, CircleX, Gauge } from "lucide-react";
import { date } from "../api";
import { StatGrid } from "../dashboards/parts";
import { Empty, Panel, Spinner, Status } from "../ui";
import { DECISION, percent, tone, VERDICT, type Report, reportUrl } from "./model";

/** Outcomes across the projects the person may see. No screenshot, log or trace is part of it. */
export function QualityReport({ report, results }: { report: Report | null; results: boolean }) {
  return (
    <Panel title="Quality report" description="Pass rate counts only passed and failed runs." icon={Gauge} id="ft-report">
      {report === null ? (
        <Spinner label="Loading the report" />
      ) : (
        <div className="stack-v">
          <StatGrid
            label="Test outcomes"
            stats={[
              { icon: CircleCheck, label: "Passed", value: report.totals.passed ?? 0, tone: "ok" },
              { icon: CircleX, label: "Failed", value: report.totals.failed ?? 0, tone: report.totals.failed ? "bad" : "" },
              { icon: Ban, label: "Blocked", value: report.totals.blocked ?? 0, tone: report.totals.blocked ? "warn" : "" },
              { icon: CircleSlash, label: "Cancelled", value: report.totals.cancelled ?? 0 },
              { icon: Gauge, label: "Pass rate", value: percent(report.pass_rate) },
            ]}
          />
          {report.projects.length === 0 ? (
            <Empty title="No runs to report">Results appear here once a test has been run.</Empty>
          ) : (
            <div className="tbl-wrap">
              <table className="tbl">
                <caption className="sr-only">Outcomes by project</caption>
                <thead>
                  <tr>
                    <th>Project</th>
                    <th>Passed</th>
                    <th>Failed</th>
                    <th>Blocked</th>
                    <th>Cancelled</th>
                    <th>Pass rate</th>
                  </tr>
                </thead>
                <tbody>
                  {report.projects.map((p) => (
                    <tr key={p.project_id ?? "organization"}>
                      <td>{p.project_name ?? "Whole organization"}</td>
                      <td className="tnum">{p.counts.passed ?? 0}</td>
                      <td className="tnum">{p.counts.failed ?? 0}</td>
                      <td className="tnum">{p.counts.blocked ?? 0}</td>
                      <td className="tnum">{p.counts.cancelled ?? 0}</td>
                      <td className="tnum">{percent(p.pass_rate)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {results && !!report.results.length && (
            <div>
              <h3 className="ch">Results</h3>
              {report.results.map((r) => (
                <details key={r.run_id}>
                  <summary>
                    <Status value={r.status} tone={tone(r.status)} /> {r.title} · {r.project_name ?? "Whole organization"} ·{" "}
                    <span className="meta">{date(r.requested_at)}</span>
                    {r.review && (
                      <>
                        {" "}
                        <Status value={DECISION[r.review.decision][1]} tone={DECISION[r.review.decision][0]} />
                      </>
                    )}
                  </summary>
                  <p className="t2">{r.summary}</p>
                  <p>
                    <a className="btn sm" href={reportUrl(r.run_id)} download>
                      Download PDF report
                    </a>
                  </p>
                  <ul>
                    {r.criteria.map((c) => (
                      <li key={c.criterion_id}>
                        <Status value={VERDICT[c.verdict][1]} tone={VERDICT[c.verdict][0]} /> {c.criterion_id} {c.text}
                      </li>
                    ))}
                  </ul>
                </details>
              ))}
            </div>
          )}
        </div>
      )}
    </Panel>
  );
}
