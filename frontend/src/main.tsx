import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  Bot,
  CheckCheck,
  ClipboardList,
  Layers,
  Monitor,
  Moon,
  Settings2,
  Sun,
  X,
} from "lucide-react";
import { api, errorMessage, json, type Page, type Prefs } from "./api";
import { Projects } from "./Projects";
import { Generate } from "./Generate";
import { Review } from "./Review";
import "./styles.css";

function Settings({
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
  useEffect(() => {
    dialog.current?.showModal();
  }, []);
  useEffect(() => {
    setDraft(prefs);
  }, [prefs]);
  async function action(test: boolean) {
    if (!draft) return;
    setBusy(true);
    setMessage("");
    try {
      const p = await api<Prefs>(
        "/settings",
        json(
          {
            model: draft.model,
            beam_size: draft.beam_size,
            vad_filter: draft.vad_filter,
          },
          "PUT",
        ),
      );
      save(p);
      if (test) {
        await api("/settings/test", { method: "POST" });
        setMessage("Provider connection verified.");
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
          <div className="kv">
            <span>Provider</span>
            <b>
              {draft.provider} ·{" "}
              {draft.configured ? "Configured" : "API key needed"}
            </b>
          </div>
          <label>
            Model
            <input
              value={draft.model}
              onChange={(e) => setDraft({ ...draft, model: e.target.value })}
            />
          </label>
          <p className="muted">
            Provider endpoints and credentials are configured in the server’s
            .env file.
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
              disabled={busy || !draft.model.trim()}
              className="primary"
              onClick={() => void action(false)}
            >
              Save settings
            </button>
            <button
              disabled={busy || !draft.model.trim()}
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
function App() {
  const [recording, setRecording] = useState(false);
  const [page, setPage] = useState<Page>("Generate");
  const [sid, setSid] = useState("");
  const [prefs, setPrefs] = useState<Prefs | null>(null);
  const [warn, setWarn] = useState("");
  const [settings, setSettings] = useState(false);
  const [theme, setTheme] = useState(
    () => localStorage.getItem("studio-theme") ?? "dark",
  );
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("studio-theme", theme);
  }, [theme]);
  useEffect(() => {
    api<Prefs>("/settings")
      .then(setPrefs)
      .catch((e) => setWarn(errorMessage(e)));
  }, []);
  const tabs = {
    Projects: Layers,
    Generate: Layers,
    Review: ClipboardList,
    Approved: CheckCheck,
  };
  return (
    <>
      <header>
        <div className="shell mast">
          <div className="brand">
            <span className="brand-icon">
              <Bot />
            </span>
            <div>
              <strong>Requirements Studio</strong>
              <small>AI-powered requirements engineering</small>
            </div>
          </div>
          <div className="top-actions">
            <button
              className="icon"
              aria-label={
                "Switch to " + (theme === "dark" ? "light" : "dark") + " theme"
              }
              onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
            >
              {theme === "dark" ? <Sun /> : <Moon />}
            </button>
            <button
              className="icon"
              aria-label="Settings"
              onClick={() => setSettings(true)}
            >
              <Settings2 />
            </button>
          </div>
        </div>
        <nav className="shell" aria-label="Workspace">
          {(Object.keys(tabs) as Page[]).map((p) => {
            const Icon = tabs[p];
            return (
              <button
                aria-current={page === p ? "page" : undefined}
                disabled={recording && p !== page}
                key={p}
                onClick={() => setPage(p)}
              >
                <Icon />
                {p === "Approved" ? "Approved requirements" : p}
              </button>
            );
          })}
        </nav>
      </header>
      <main className="shell">
        {warn && (
          <p role="alert" className="notice error">
            {warn}
          </p>
        )}
        <div hidden={page !== "Generate"}>
          <Generate
            onRecordingChange={setRecording}
            prefs={prefs}
            onReview={(id) => {
              setSid(id);
              setPage("Review");
            }}
          />
        </div>
        {page === "Projects" && <Projects/>}
        {(page === "Review" || page === "Approved") && (
          <Review
            key={page}
            approved={page === "Approved"}
            sid={sid}
            setSid={setSid}
          />
        )}
      </main>
      <footer className="shell app-footer">
        <Monitor />
        Local workspace
        <span>
          {prefs?.provider ?? "Provider offline"}
          {prefs ? " / " + prefs.model : ""}
        </span>
      </footer>
      {settings && (
        <Settings
          prefs={prefs}
          save={setPrefs}
          close={() => setSettings(false)}
        />
      )}
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
