import { useEffect, useRef, useState } from "react";
import { Settings2, X } from "lucide-react";
import {
  api,
  errorMessage,
  json,
  type ConnectionResult,
  type ModelList,
  type Prefs,
} from "./api";

export function Settings({
  prefs,
  save,
  close,
}: {
  prefs: Prefs | null;
  save: (p: Prefs) => void;
  close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [draft, setDraft] = useState(prefs);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [models, setModels] = useState<ModelList | null>(null);
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  useEffect(() => {
    setDraft(prefs);
  }, [prefs]);
  const chosen = draft?.provider ?? "";
  const summary = draft?.providers?.find((p) => p.provider === chosen);
  useEffect(() => {
    if (!chosen) return;
    let live = true;
    setModels(null);
    api<ModelList>("/settings/models?name=" + encodeURIComponent(chosen))
      .then((m) => {
        if (live) setModels(m);
      })
      .catch(() => {
        if (live) setModels(null);
      });
    return () => {
      live = false;
    };
  }, [chosen]);
  function pick(provider: string) {
    if (!draft) return;
    const next = draft.providers.find((p) => p.provider === provider);
    setMessage("");
    setDraft({
      ...draft,
      provider,
      model: draft.models?.[provider] ?? next?.model ?? "",
      base_url: next?.base_url ?? "",
      local: next?.local ?? false,
      configured: next?.configured ?? false,
      provider_label: next?.label ?? provider,
    });
  }
  async function action(test: boolean) {
    if (!draft) return;
    setBusy(true);
    setMessage("");
    try {
      const p = await api<Prefs>(
        "/settings",
        json(
          {
            provider: draft.provider,
            model: draft.model.trim(),
            beam_size: draft.beam_size,
            vad_filter: draft.vad_filter,
          },
          "PUT",
        ),
      );
      save(p);
      setDraft(p);
      if (test) {
        const result = await api<ConnectionResult>(
          "/settings/test",
          json({ provider: p.provider, model: p.model }, "POST"),
        );
        setMessage(
          result.structured_output === "ok"
            ? `Connected to ${p.provider_label} with ${result.model}. Structured output is supported.`
            : `Connected to ${p.provider_label} with ${result.model}, but structured output is not supported. ${result.detail}`,
        );
      } else setMessage("Settings saved.");
    } catch (e) {
      setMessage(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <dialog ref={dialog} onCancel={close}>
      <div className="panel-title">
        <Settings2 />
        <h2>Settings</h2>
        <button className="icon" aria-label="Close settings" onClick={close}>
          <X />
        </button>
      </div>
      {draft ? (
        <>
          <label>
            Provider
            <select
              value={draft.provider}
              onChange={(e) => pick(e.target.value)}
            >
              {draft.providers.map((p) => (
                <option key={p.provider} value={p.provider}>
                  {p.label}
                  {p.configured ? "" : " (not configured)"}
                </option>
              ))}
            </select>
          </label>
          <div className="kv">
            <span>Endpoint</span>
            <b>
              <span className={summary?.local ? "alignment strong" : "alignment neutral"}>
                {summary?.local ? "Local inference" : "Cloud provider"}
              </span>{" "}
              {summary?.base_url || "Not configured"}
            </b>
          </div>
          <div className="kv">
            <span>Credential</span>
            <b>
              {draft.configured
                ? summary?.local
                  ? "No key required"
                  : "Configured on the server"
                : "API key needed in the server .env file"}
            </b>
          </div>
          <label>
            Model
            {models && models.models.length > 0 ? (
              <select
                value={draft.model}
                onChange={(e) => setDraft({ ...draft, model: e.target.value })}
              >
                {(models.models.includes(draft.model) || !draft.model
                  ? models.models
                  : [draft.model, ...models.models]
                ).map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            ) : (
              <input
                value={draft.model}
                onChange={(e) => setDraft({ ...draft, model: e.target.value })}
              />
            )}
          </label>
          {summary?.local && draft.configured && models && (
            <p className="muted" role="note">
              {models.reachable
                ? models.models.length
                  ? `Local server reachable · ${models.models.length} model(s) available`
                  : "Local server reachable · no model loaded"
                : "Local server not reachable at its configured address"}
            </p>
          )}
          {models && models.source === "manual" && (
            <p className="muted">
              {models.detail || "Enter a model identifier for this provider."}
            </p>
          )}
          <p className="muted">
            Provider endpoints and credentials are configured in the server’s
            .env file. Switching between configured providers needs no restart.
          </p>
          <h3>Speech recognition</h3>
          <p>
            {draft.speech_model} · {draft.device.toUpperCase()} ·{" "}
            {draft.compute}
          </p>
          <label>
            Beam size
            <input
              type="number"
              min={1}
              max={10}
              value={draft.beam_size}
              onChange={(e) =>
                setDraft({ ...draft, beam_size: Number(e.target.value) })
              }
            />
          </label>
          <label className="check">
            <input
              type="checkbox"
              checked={draft.vad_filter}
              onChange={(e) =>
                setDraft({ ...draft, vad_filter: e.target.checked })
              }
            />
            Filter silence
          </label>
          <div className="actions">
            <button
              disabled={busy || !draft.model.trim() || !draft.configured}
              className="primary"
              onClick={() => void action(false)}
            >
              Save configuration
            </button>
            <button
              disabled={busy || !draft.model.trim() || !draft.configured}
              onClick={() => void action(true)}
            >
              Save and test connection
            </button>
          </div>
        </>
      ) : (
        <p>Settings unavailable. Check the backend connection.</p>
      )}
      {message && (
        <p className="notice" role="status">
          {message}
        </p>
      )}
    </dialog>
  );
}
