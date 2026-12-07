import { useEffect, useState } from "react";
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
} from "lucide-react";
import { api, errorMessage, type Page, type Prefs } from "./api";
import { Settings } from "./Settings";
import { Projects } from "./Projects";
import { Generate } from "./Generate";
import { Review } from "./Review";
import "./styles.css";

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
          {prefs?.provider_label ?? "Provider offline"}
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
