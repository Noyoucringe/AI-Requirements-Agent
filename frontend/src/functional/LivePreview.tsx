import { useEffect, useState } from "react";
import { api, errorMessage } from "../api";
import { Note, Panel, Status } from "../ui";
import { BASE, tone, type Live, type LiveAction } from "./model";

const POLL_MS = 700;

const describe = (a: LiveAction) =>
  a.action === "assert"
    ? `Checked "${a.element}": ${a.status}`
    : a.action === "navigate"
    ? `Opened ${a.path}`
    : a.action === "type"
      ? `Typing in ${a.element}${a.characters === undefined ? " (hidden)" : ` (${a.characters} characters)`}`
      : a.action === "click"
        ? `Clicked ${a.element}`
        : a.action === "select"
          ? `Chose a value in ${a.element}`
          : a.action === "scroll"
            ? "Scrolled"
            : `Pressed ${a.action.replace("key ", "")}`;
const time = (at: string) => new Date(at).toLocaleTimeString();
const percent = (part: number, whole: number) => `${(100 * part) / whole}%`;

/** What the run's browser is showing, while the run lasts. Every picture, position and action comes
 *  from that browser: nothing here is replayed or animated on its own. */
export function LivePreview({ runId }: { runId: string }) {
  const [live, setLive] = useState<Live | null>(null);
  const [error, setError] = useState("");
  const [broken, setBroken] = useState(false);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    let stopped = false;
    const ask = async () => {
      try {
        const next = await api<Live>(`${BASE}/runs/${runId}/live`);
        if (stopped) return;
        setLive(next);
        setError("");
        if (!next.active) return; // finished or stopped: no more updates
      } catch (e) {
        if (stopped) return;
        setError(errorMessage(e));
      }
      timer = setTimeout(() => void ask(), POLL_MS);
    };
    setLive(null);
    void ask();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [runId]);

  const action = live?.action;
  const viewport = live?.viewport;
  // Only draw over the picture of the participant the action belongs to.
  const marked = action && viewport && action.actor === live.actor ? action : null;
  const box = marked?.box;
  const cursor = marked?.cursor ?? (box ? [box[0] + box[2] / 2, box[1] + box[3] / 2] : null);

  return (
    <Panel title="Live preview" id="ft-live">
      <div className="stack-v gap-sm">
        {error && (
          <Note tone="warn" role="alert">
            The preview is not updating: {error}
          </Note>
        )}
        {live?.error && (
          <Note tone="bad" role="alert">
            {live.error}
          </Note>
        )}
        {live?.mode_note && <Note tone="info">{live.mode_note}</Note>}
        {!!live?.actors.length && (
          <div className="row gap-sm meta" style={{ flexWrap: "wrap" }} aria-label="Browser contexts">
            Browser contexts:
            {live.actors.map((actor) => (
              <span key={actor} className={"chip" + (actor === live.actor ? " info" : "")} aria-current={actor === live.actor}>
                {actor.replaceAll("_", " ")}
                {actor === live.actor ? " (shown)" : ""}
              </span>
            ))}
          </div>
        )}
        {live && live.frame > 0 && viewport ? (
          <div className="ft-frame">
            <img
              src={`/api${BASE}/runs/${runId}/live/frame?n=${live.frame}`}
              alt={`Browser of ${live.actor.replaceAll("_", " ")}`}
              onError={() => setBroken(true)}
              onLoad={() => setBroken(false)}
            />
            {box && (
              <span
                className="ft-box"
                data-testid="ft-box"
                style={{ left: percent(box[0], viewport.width), top: percent(box[1], viewport.height), width: percent(box[2], viewport.width), height: percent(box[3], viewport.height) }}
              />
            )}
            {cursor && (
              <span
                className="ft-cursor"
                data-testid="ft-cursor"
                style={{ left: percent(cursor[0], viewport.width), top: percent(cursor[1], viewport.height) }}
              />
            )}
          </div>
        ) : (
          <p className="meta" role="status">
            {live && !live.active ? "The run has finished; its screenshots are below." : "Waiting for the first picture from the browser."}
          </p>
        )}
        {broken && <p className="meta">The picture is not available at the moment.</p>}
        {live && (
          <dl className="ft-now">
            <dt>Page</dt>
            <dd>{live.path || "–"}</dd>
            <dt>Step</dt>
            <dd>
              {live.step ? (
                <>
                  {live.step.title} <Status value={live.step.status} tone={tone(live.step.status)} />
                </>
              ) : (
                "–"
              )}
            </dd>
            <dt>Action</dt>
            <dd>{action ? `${describe(action)} at ${time(action.at)}` : "–"}</dd>
          </dl>
        )}
        {!!live?.events.length && (
          <details>
            <summary>Recent actions</summary>
            <ol className="meta">
              {live.events.map((e) => (
                <li key={e.seq}>
                  {time(e.at)} · {e.actor.replaceAll("_", " ")} · {describe(e)}
                </li>
              ))}
            </ol>
          </details>
        )}
      </div>
    </Panel>
  );
}
