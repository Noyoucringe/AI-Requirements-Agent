import { useCallback, useEffect, useState } from "react";
import { api, errorMessage, json } from "../api";
import { Note, Status } from "../ui";
import { BASE } from "./model";

type Defect = {
  id: string;
  severity: string;
  feature: string;
  expected: string;
  actual: string;
  review: { state: string; version: number; issue: { key: string; url: string } | null };
};

/** A person decides what the automated session only suspected. Nothing leaves the application before approval. */
export function DefectReview({ sessionId, canPublish }: { sessionId: string; canPublish: boolean }) {
  const [defects, setDefects] = useState<Defect[] | null>(null);
  const [note, setNote] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    setDefects((await api<{ defects: Defect[] }>(`${BASE}/sessions/${sessionId}/defects`)).defects);
  }, [sessionId]);
  useEffect(() => {
    load().catch((e) => setError(errorMessage(e)));
  }, [load]);
  const act = async (run: () => Promise<unknown>) => {
    setError("");
    try {
      await run();
      await load();
    } catch (e) {
      setError(errorMessage(e));
    }
  };
  const decide = (d: Defect, decision: string) =>
    act(() => api(`${BASE}/sessions/${sessionId}/defects/${d.id}/review`, json({ decision, note: note[d.id] ?? "", version: d.review.version })));
  const publish = (d: Defect) => act(() => api(`${BASE}/sessions/${sessionId}/defects/${d.id}/publish`, json({})));
  if (!defects?.length && !error) return null;
  return (
    <section aria-label="Defect review" className="stack-v gap-sm">
      <div className="row gap-sm" style={{ flexWrap: "wrap" }}>
        <b>Defect review</b>
        <a className="btn sm" href={`${BASE}/sessions/${sessionId}/report.xlsx`}>Download Excel report</a>
      </div>
      {error && <Note tone="bad" role="alert">{error}</Note>}
      {defects?.map((d) => {
        const final = d.review.state === "approved" || d.review.state === "rejected";
        return (
          <div key={d.id} className="stack-v gap-sm">
            <div className="row gap-sm" style={{ flexWrap: "wrap" }}>
              <b>{d.id}</b> <span className="chip">{d.severity}</span> <Status value={d.review.state} />
              <span>{d.feature}</span>
              {d.review.issue && <a href={d.review.issue.url} target="_blank" rel="noreferrer">{d.review.issue.key}</a>}
            </div>
            <p className="meta">Expected · {d.expected} · Actual · {d.actual}</p>
            {!final && (
              <div className="row gap-sm" style={{ flexWrap: "wrap" }}>
                <input aria-label={`Note for ${d.id}`} placeholder="Why (required to reject or investigate)" value={note[d.id] ?? ""}
                  onChange={(e) => setNote({ ...note, [d.id]: e.target.value })} />
                <button className="btn sm" onClick={() => void decide(d, "approved")}>Approve</button>
                <button className="btn sm" onClick={() => void decide(d, "rejected")}>Reject</button>
                <button className="btn sm" onClick={() => void decide(d, "needs_investigation")}>Needs investigation</button>
              </div>
            )}
            {canPublish && d.review.state === "approved" && !d.review.issue && (
              <button className="btn sm" onClick={() => void publish(d)}>Publish to Jira</button>
            )}
          </div>
        );
      })}
    </section>
  );
}
