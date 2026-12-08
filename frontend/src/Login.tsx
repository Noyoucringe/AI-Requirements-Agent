import { useState, type FormEvent } from "react";
import {
  Eye,
  EyeOff,
  FileSearch,
  FolderLock,
  Gauge,
  Layers,
  ShieldCheck,
} from "lucide-react";
import { api, errorMessage, json, type AuthState, type FederatedStatus } from "./api";
import { Logo, ProviderMark } from "./Brand";
import { Cancelled, clientConfigured, federatedToken } from "./firebase";
import { Note } from "./ui";

const capabilities = [
  {
    icon: Layers,
    title: "Multi-source requirement capture",
    text: "Combine documents, spreadsheets, recordings and notes in one analysis.",
  },
  {
    icon: FileSearch,
    title: "Traceable evidence",
    text: "Every requirement links to the exact source passage it came from.",
  },
  {
    icon: Gauge,
    title: "Context alignment review",
    text: "Heuristic scores and open questions guide human review.",
  },
  {
    icon: ShieldCheck,
    title: "Controlled approval",
    text: "Approved requirements are frozen with their full revision history.",
  },
];

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function Login({
  configured,
  federated,
  onSignedIn,
}: {
  configured: boolean;
  federated?: FederatedStatus;
  onSignedIn: (state: AuthState) => void;
}) {
  const [registering, setRegistering] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [touched, setTouched] = useState(false);
  const [error, setError] = useState("");
  const [sso, setSso] = useState("");
  // Google is offered only when the server can verify its tokens and this build has the
  // Firebase web configuration. Either half missing means the button would always fail.
  const google = Boolean(federated?.providers?.google?.available) && clientConfigured;
  const selfRegistration = google && Boolean(federated?.registration);
  const emailError = !email.trim()
    ? "Enter your email address."
    : !EMAIL.test(email.trim())
      ? "Enter a valid email address."
      : "";
  const passwordError = password ? "" : "Enter your password.";

  async function submit(e: FormEvent) {
    e.preventDefault();
    setTouched(true);
    setError("");
    if (emailError || passwordError) return;
    setBusy(true);
    try {
      onSignedIn(
        await api<AuthState>("/auth/login", json({ email: email.trim(), password })),
      );
    } catch (err) {
      setError(errorMessage(err));
      setPassword("");
    } finally {
      setBusy(false);
    }
  }

  /** Run the provider popup, then exchange the verified token for a QCOE session. */
  async function federatedSignIn() {
    setError("");
    setSso("google");
    try {
      const id_token = await federatedToken("google");
      onSignedIn(await api<AuthState>("/auth/federated", json({ id_token })));
    } catch (err) {
      // Closing the popup is not an error worth reporting.
      if (!(err instanceof Cancelled)) setError(errorMessage(err));
    } finally {
      setSso("");
    }
  }

  return (
    <div className="auth">
      <aside className="auth-brand">
        <Logo surface="dark" height={38} className="logo" />
        <div className="stack-v gap-sm">
          <span className="eyebrow">QCOE · AI-Native Quality Engineering Platform</span>
          <h1>Turn stakeholder input into reviewable requirements.</h1>
          <p className="lead">
            Requirements Studio analyses project material locally and produces traceable,
            reviewable requirements for your quality engineering teams.
          </p>
        </div>
        <ul className="auth-caps">
          {capabilities.map(({ icon: Icon, title, text }) => (
            <li key={title}>
              <span className="cap-ic">
                <Icon aria-hidden />
              </span>
              <div>
                <b>{title}</b>
                <span>{text}</span>
              </div>
            </li>
          ))}
        </ul>
        <p className="auth-foot">© Thought Frameworks · QCOE Requirements Studio</p>
      </aside>
      <main className="auth-form-wrap">
        {registering ? (
          <div className="auth-form" aria-label="Create account">
            <div className="stack-v gap-sm">
              <h2>Create account</h2>
              <p className="t2">Get started with QCOE.</p>
            </div>
            {error && (
              <Note tone="bad" role="alert">
                {error}
              </Note>
            )}
            <button
              type="button"
              className="btn lg sso-wide"
              disabled={!!sso}
              onClick={federatedSignIn}
            >
              {sso === "google" ? (
                <span className="spin" aria-hidden />
              ) : (
                <ProviderMark provider="google" size={20} />
              )}
              {sso === "google" ? "Creating your workspace…" : "Sign up with Google"}
            </button>
            <p className="meta center">No separate password required.</p>
            <ul className="auth-points">
              <li>
                <ShieldCheck aria-hidden /> Verified Google identity
              </li>
              <li>
                <FolderLock aria-hidden /> Private project access
              </li>
            </ul>
            <p className="meta center">
              Already registered?{" "}
              <button
                type="button"
                className="linkbtn"
                onClick={() => {
                  setRegistering(false);
                  setError("");
                }}
              >
                Sign in
              </button>
            </p>
          </div>
        ) : (
        <form className="auth-form" onSubmit={submit} noValidate aria-label="Sign in">
          <div className="stack-v gap-sm">
            <h2>Welcome back</h2>
            <p className="t2">Sign in to your QCOE workspace.</p>
          </div>
          {!configured && (
            <Note tone="warn">
              No account is configured on this server. An administrator can create one with{" "}
              <code>python -m backend.account --email you@company.com</code>.
            </Note>
          )}
          {error && (
            <Note tone="bad" role="alert">
              {error}
            </Note>
          )}
          <div className="field">
            <label htmlFor="email">Email</label>
            <input
              id="email"
              className={"input" + (touched && emailError ? " bad" : "")}
              type="email"
              autoComplete="username"
              value={email}
              disabled={busy}
              aria-invalid={touched && !!emailError}
              aria-describedby={touched && emailError ? "email-err" : undefined}
              onChange={(e) => setEmail(e.target.value)}
            />
            {touched && emailError && (
              <span className="err" id="email-err">
                {emailError}
              </span>
            )}
          </div>
          <div className="field">
            <label htmlFor="password">Password</label>
            <div className="pw">
              <input
                id="password"
                className={"input" + (touched && passwordError ? " bad" : "")}
                type={show ? "text" : "password"}
                autoComplete="current-password"
                value={password}
                disabled={busy}
                aria-invalid={touched && !!passwordError}
                aria-describedby={touched && passwordError ? "pw-err" : undefined}
                onChange={(e) => setPassword(e.target.value)}
              />
              <button
                type="button"
                className="iconbtn"
                aria-label={show ? "Hide password" : "Show password"}
                aria-pressed={show}
                onClick={() => setShow(!show)}
              >
                {show ? <EyeOff /> : <Eye />}
              </button>
            </div>
            {touched && passwordError && (
              <span className="err" id="pw-err">
                {passwordError}
              </span>
            )}
          </div>
          <button className="btn primary lg" type="submit" disabled={busy}>
            {busy && <span className="spin" aria-hidden />}
            {busy ? "Signing in…" : "Sign In"}
          </button>
          <p className="meta">
            Trouble signing in? Contact your administrator. Self-service password reset is not
            available.
          </p>
          <div className="or">or</div>
          <div className="sso">
            <button type="button" className="btn" disabled aria-disabled="true">
              <span className="sso-row">
                <ProviderMark provider="microsoft" />
                Microsoft
              </span>
              <small>Coming soon</small>
            </button>
            <button
              type="button"
              className="btn"
              disabled={!google || busy || !!sso}
              aria-disabled={!google || busy || !!sso}
              onClick={google ? federatedSignIn : undefined}
            >
              <span className="sso-row">
                {sso === "google" ? (
                  <span className="spin" aria-hidden />
                ) : (
                  <ProviderMark provider="google" />
                )}
                Google
              </span>
              <small>
                {sso === "google"
                  ? "Signing in…"
                  : !google
                    ? "Coming soon"
                    : selfRegistration
                      ? "Sign in, or register on first use"
                      : "Continue with Google"}
              </small>
            </button>
          </div>
          {selfRegistration && (
            <p className="meta center">
              New to QCOE?{" "}
              <button type="button" className="linkbtn" onClick={() => setRegistering(true)}>
                Create an account
              </button>
            </p>
          )}
        </form>
        )}
      </main>
    </div>
  );
}
