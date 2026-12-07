import { useEffect, useState } from "react";
import { Cloud, Cpu, Mic, Plug, Server, Settings2, Wrench } from "lucide-react";
import {
  api,
  errorMessage,
  json,
  type ConnectionResult,
  type ModelList,
  type Prefs,
  type ProviderSummary,
} from "./api";
import { Note, PageHeader, Panel, Spinner, Status } from "./ui";

const LOCAL = ["lmstudio", "ollama"];
const groups: { title: string; icon: typeof Cloud; match: (p: ProviderSummary) => boolean }[] = [
  { title: "Cloud providers", icon: Cloud, match: (p) => !p.local && p.provider !== "custom" },
  { title: "Local inference", icon: Server, match: (p) => p.local && LOCAL.includes(p.provider) },
  {
    title: "Custom endpoint",
    icon: Wrench,
    match: (p) => p.provider === "custom" || (p.local && !LOCAL.includes(p.provider)),
  },
];
const MODEL = /^[A-Za-z0-9][A-Za-z0-9._:/@ -]{0,199}$/;

type Tested = ConnectionResult & { at: string; label: string };

export function Settings({ prefs, save }: { prefs: Prefs | null; save: (p: Prefs) => void }) {
  const [draft, setDraft] = useState(prefs);
  const [busy, setBusy] = useState<"" | "save" | "test">("");
  const [message, setMessage] = useState<{ tone?: "bad" | "warn"; text: string } | null>(null);
  const [models, setModels] = useState<ModelList | null>(null);
  const [loadingModels, setLoadingModels] = useState(false);
  const [tested, setTested] = useState<Tested | null>(null);
  useEffect(() => setDraft(prefs), [prefs]);
  const chosen = draft?.provider ?? "";
  const summary = draft?.providers?.find((p) => p.provider === chosen);
  useEffect(() => {
    if (!chosen) return;
    let live = true;
    setModels(null);
    setLoadingModels(true);
    api<ModelList>("/settings/models?name=" + encodeURIComponent(chosen))
      .then((m) => {
        if (live) setModels(m);
      })
      .catch(() => {
        if (live) setModels(null);
      })
      .finally(() => {
        if (live) setLoadingModels(false);
      });
    return () => {
      live = false;
    };
  }, [chosen]);

  if (!draft)
    return (
      <>
        <PageHeader title="AI Settings" />
        {prefs === null ? (
          <Spinner label="Loading settings…" />
        ) : (
          <Note tone="bad">Settings unavailable. Check the backend connection.</Note>
        )}
      </>
    );

  const model = draft.model.trim();
  const modelError = !model
    ? "Enter a model identifier."
    : !MODEL.test(model)
      ? "Start with a letter or number and use only letters, numbers, spaces and . _ : / @ -"
      : "";
  const dirty =
    !!prefs &&
    (prefs.provider !== draft.provider ||
      prefs.model !== draft.model ||
      prefs.beam_size !== draft.beam_size ||
      prefs.vad_filter !== draft.vad_filter);
  const ready = !!summary?.configured && !modelError;

  function pick(provider: string) {
    if (!draft) return;
    const next = draft.providers.find((p) => p.provider === provider);
    setMessage(null);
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

  async function persist() {
    if (!draft) return;
    setBusy("save");
    setMessage(null);
    try {
      const p = await api<Prefs>(
        "/settings",
        json(
          {
            provider: draft.provider,
            model,
            beam_size: draft.beam_size,
            vad_filter: draft.vad_filter,
          },
          "PUT",
        ),
      );
      save(p);
      setDraft(p);
      setMessage({ text: "Configuration saved. New analyses use " + p.provider_label + " · " + p.model + "." });
    } catch (e) {
      setMessage({ tone: "bad", text: errorMessage(e) });
    } finally {
      setBusy("");
    }
  }

  /** Tests the selected provider and model without saving or changing the active provider. */
  async function test() {
    if (!draft) return;
    setBusy("test");
    setMessage(null);
    try {
      const result = await api<ConnectionResult>(
        "/settings/test",
        json({ provider: draft.provider, model }, "POST"),
      );
      setTested({ ...result, at: new Date().toLocaleTimeString(), label: draft.provider_label });
      setMessage(
        result.structured_output === "ok"
          ? {
              text: `Connected to ${draft.provider_label} with ${result.model}. Structured output is supported.`,
            }
          : {
              tone: "warn",
              text: `Connected to ${draft.provider_label} with ${result.model}, but structured output is not supported. ${result.detail}`,
            },
      );
    } catch (e) {
      setTested(null);
      setMessage({ tone: "bad", text: errorMessage(e) });
    } finally {
      setBusy("");
    }
  }

  const active = prefs?.providers.find((p) => p.provider === prefs.provider);
  const options =
    models && models.models.length
      ? models.models.includes(draft.model) || !draft.model
        ? models.models
        : [draft.model, ...models.models]
      : [];

  return (
    <>
      <PageHeader
        title="AI Settings"
        description="Choose the provider and model used for requirement extraction and alignment evaluation. Changes apply to new analyses only; running and completed analyses keep the configuration they started with."
      />
      <div className="set-grid">
        <div className="stack-v">
          <Panel
            title="Inference provider"
            icon={Plug}
            description="Endpoints and credentials are configured on the server in the .env file. Credentials are never shown here."
            bodyClass=""
          >
            <fieldset style={{ border: 0, margin: 0, padding: 0 }} disabled={!!busy}>
              <legend className="sr-only">Provider</legend>
              {groups.map(({ title, icon: Icon, match }) => {
                const rows = draft.providers.filter(match);
                if (!rows.length) return null;
                return (
                  <div className="pv-group" key={title}>
                    <div className="pv-gh">
                      <Icon aria-hidden />
                      {title}
                    </div>
                    {rows.map((p) => (
                      <label
                        key={p.provider}
                        className={
                          "pv" + (p.provider === chosen ? " on" : "") + (p.configured ? "" : " off")
                        }
                      >
                        <input
                          type="radio"
                          name="provider"
                          value={p.provider}
                          checked={p.provider === chosen}
                          onChange={() => pick(p.provider)}
                        />
                        <span className="pv-name pv-c1">{p.label}</span>
                        <span className="meta grow" style={{ minWidth: 0, overflowWrap: "anywhere" }}>
                          {p.base_url || "No endpoint configured"}
                        </span>
                        <Status
                          value={
                            p.configured
                              ? p.local
                                ? "No key required"
                                : "Key configured"
                              : "Not configured"
                          }
                          tone={p.configured ? "ok" : "neu"}
                        />
                      </label>
                    ))}
                  </div>
                );
              })}
            </fieldset>
            {!summary?.configured && (
              <div className="panel-b">
                <Note tone="warn">
                  {summary?.label ?? "This provider"} is not configured on the server. Add its
                  settings to the local .env file and restart the backend, or choose a configured
                  provider.
                </Note>
              </div>
            )}
          </Panel>

          <Panel title="Model" icon={Cpu}>
            <div className="stack-v gap">
              <div className="field">
                <label htmlFor="model">Model</label>
                {options.length ? (
                  <select
                    id="model"
                    className="select"
                    value={draft.model}
                    disabled={!!busy}
                    onChange={(e) => setDraft({ ...draft, model: e.target.value })}
                  >
                    {options.map((m) => (
                      <option key={m} value={m}>
                        {m}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    id="model"
                    className={"input" + (modelError ? " bad" : "")}
                    value={draft.model}
                    disabled={!!busy}
                    aria-invalid={!!modelError}
                    aria-describedby="model-help"
                    onChange={(e) => setDraft({ ...draft, model: e.target.value })}
                    placeholder="Model identifier"
                  />
                )}
                <span className={modelError ? "err" : "meta"} id="model-help">
                  {modelError ||
                    (loadingModels
                      ? "Checking available models…"
                      : models?.source === "discovery"
                        ? `${models.models.length} model${models.models.length === 1 ? "" : "s"} listed by the provider.`
                        : models?.detail || "Enter the model identifier exactly as the provider names it.")}
                </span>
              </div>
              {summary?.local && summary.configured && models && !loadingModels && (
                <Status
                  value={
                    models.reachable
                      ? models.models.length
                        ? "Local server reachable"
                        : "Reachable · no model loaded"
                      : "Local server not reachable"
                  }
                  tone={models.reachable ? (models.models.length ? "ok" : "warn") : "bad"}
                />
              )}
              <p className="meta">
                Requirements are generated with structured output. Use Test Connection to check
                that the selected model supports it before saving.
              </p>
            </div>
          </Panel>

          <Panel title="Speech recognition" icon={Mic} description="Local transcription for recordings, audio and video.">
            <div className="adv">
              <dl className="kv kv-stack">
                <dt>Speech model</dt>
                <dd>{draft.speech_model}</dd>
                <dt>Device and precision</dt>
                <dd>
                  {draft.device.toUpperCase()} · {draft.compute}
                </dd>
              </dl>
              <div className="stack-v gap">
                <div className="field">
                  <label htmlFor="beam">Beam size</label>
                  <input
                    id="beam"
                    className="input"
                    type="number"
                    min={1}
                    max={10}
                    value={draft.beam_size}
                    disabled={!!busy}
                    onChange={(e) => setDraft({ ...draft, beam_size: Number(e.target.value) })}
                  />
                  <span className="meta">Higher values can improve accuracy and take longer.</span>
                </div>
                <label className="check">
                  <input
                    type="checkbox"
                    checked={draft.vad_filter}
                    disabled={!!busy}
                    onChange={(e) => setDraft({ ...draft, vad_filter: e.target.checked })}
                  />
                  Filter silence
                </label>
              </div>
            </div>
          </Panel>

          {message && (
            <Note tone={message.tone} role={message.tone === "bad" ? "alert" : "status"}>
              {message.text}
            </Note>
          )}
          <div className="actionbar">
            <span className="grow meta">
              {dirty ? "You have unsaved changes." : "No unsaved changes."} Testing does not save
              or change the active provider.
            </span>
            <button
              type="button"
              className="btn"
              disabled={!!busy || !ready}
              onClick={() => void test()}
            >
              {busy === "test" && <span className="spin" aria-hidden />}
              Test Connection
            </button>
            <button
              type="button"
              className="btn primary"
              disabled={!!busy || !ready || !dirty}
              onClick={() => void persist()}
            >
              {busy === "save" && <span className="spin" aria-hidden />}
              Save Configuration
            </button>
          </div>
        </div>

        <aside className="set-side stack-v">
          <Panel title="Active configuration" icon={Settings2} description="Used by new analyses.">
            {prefs ? (
              <dl className="kv kv-stack">
                <dt>Provider</dt>
                <dd>{prefs.provider_label}</dd>
                <dt>Model</dt>
                <dd style={{ overflowWrap: "anywhere" }}>{prefs.model || "Not set"}</dd>
                <dt>Mode</dt>
                <dd>{prefs.local ? "Local inference" : "Cloud inference"}</dd>
                <dt>Endpoint</dt>
                <dd style={{ overflowWrap: "anywhere" }}>{active?.base_url || prefs.base_url || "Not configured"}</dd>
                <dt>Credential</dt>
                <dd>
                  {prefs.configured
                    ? prefs.local
                      ? "No key required"
                      : "Configured on the server"
                    : "Missing on the server"}
                </dd>
              </dl>
            ) : null}
          </Panel>
          <Panel title="Last connection test" description="From this page visit only.">
            {tested ? (
              <dl className="kv kv-stack">
                <dt>Target</dt>
                <dd>
                  {tested.label} · {tested.model}
                </dd>
                <dt>Connectivity</dt>
                <dd>
                  <Status value={tested.connectivity === "ok" ? "Connected" : tested.connectivity} />
                </dd>
                <dt>Structured output</dt>
                <dd>
                  <Status
                    value={tested.structured_output === "ok" ? "Supported" : "Not supported"}
                    tone={tested.structured_output === "ok" ? "ok" : "warn"}
                  />
                </dd>
                <dt>Tested at</dt>
                <dd>{tested.at}</dd>
              </dl>
            ) : (
              <p className="meta">
                No test has been run. Test Connection sends one short synthetic request to the
                selected provider.
              </p>
            )}
          </Panel>
        </aside>
      </div>
    </>
  );
}
