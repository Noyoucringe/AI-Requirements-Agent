import { useCallback, useEffect, useState, type FormEvent } from "react";
import { KeyRound, Link2, ShieldCheck } from "lucide-react";
import {
  api,
  date,
  errorMessage,
  json,
  type Connected,
  type ConnectedProvider,
} from "./api";
import { ProviderMark } from "./Brand";
import { Cancelled, clientConfigured, federatedToken, type ProviderKey } from "./firebase";
import { Note, PageHeader, Panel, Spinner, Status } from "./ui";

/** A pending link or unlink, waiting for the account password to confirm it. */
type Pending = { provider: ConnectedProvider; action: "link" | "unlink" };

const keyOf = (provider: string) => provider.replace(/\..*$/, "") as ProviderKey;

export function AccountSecurity({
  email,
  name,
  hasPassword = true,
}: {
  email?: string;
  name?: string;
  /** False for a Google-only account: it has no password to confirm. */
  hasPassword?: boolean;
}) {
  const [state, setState] = useState<Connected | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [pending, setPending] = useState<Pending | null>(null);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    api<Connected>("/auth/identities")
      .then((c) => {
        setState(c);
        setError("");
      })
      .catch((e) => setError(errorMessage(e)));
  }, []);
  useEffect(load, [load]);

  function open(provider: ConnectedProvider, action: "link" | "unlink") {
    setError("");
    setNotice("");
    setPassword("");
    setPending({ provider, action });
  }

  /**
   * Confirm with the account password, then link or unlink.
   *
   * Linking runs the provider popup only after the password has been typed, so the token is
   * fresh when the server verifies it. Unlinking ends every session that provider issued, so
   * the caller may be signed out by its own request.
   */
  async function confirm(e: FormEvent) {
    e.preventDefault();
    if (!pending || (hasPassword && !password)) return;
    const { provider, action } = pending;
    setBusy(true);
    setError("");
    try {
      if (action === "link") {
        const id_token = await federatedToken(keyOf(provider.provider));
        setState(await api<Connected>("/auth/identities", json({ password, id_token })));
        setNotice(`${provider.label} is now linked to this account.`);
      } else {
        setState(
          await api<Connected>(
            `/auth/identities/${provider.provider}/unlink`,
            json({ password }),
          ),
        );
        setNotice(
          `${provider.label} is no longer linked. Any session it started has been ended.`,
        );
      }
      setPending(null);
      setPassword("");
    } catch (err) {
      if (err instanceof Cancelled) setError("That sign-in window was closed.");
      else setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const last = state?.last_login_provider;
  const lastLabel =
    last === "password"
      ? state?.password.label
      : (state?.providers.find((p) => p.provider === last)?.label ?? last ?? "—");

  return (
    <>
      <PageHeader
        title="Account & Security"
        description="Review how this account signs in and which identity providers are linked to it."
        meta={
          <>
            <span>{name ?? "This account"}</span>
            <span>·</span>
            <span>{email ?? "—"}</span>
          </>
        }
      />
      {error && (
        <Note tone="bad" role="alert">
          {error}
        </Note>
      )}
      {notice && (
        <Note tone="info" role="status">
          {notice}
        </Note>
      )}
      <Panel
        title="Connected accounts"
        icon={Link2}
        description="A provider can sign in to this workspace only while it is linked here, and the provider account must use this account's own email address. Linking and unlinking always need your account password."
      >
        {!state ? (
          <Spinner label="Loading sign-in methods…" />
        ) : (
          <div className="linked-list">
            <div className="linked">
              <span className="pv-mark" style={{ width: 18, height: 18 }} aria-hidden>
                <KeyRound size={11} />
              </span>
              <div>
                <b>{state.password.label}</b>
                <span>
                  {state.password.linked
                    ? "Always available. It cannot be removed from this screen."
                    : "Not set. This account signs in with Google only."}
                </span>
              </div>
              <Status
                value={state.password.linked ? "Enabled" : "Not set"}
                tone={state.password.linked ? "ok" : "neu"}
              />
            </div>
            {state.providers.map((p) => (
              <div className="linked" key={p.provider}>
                <ProviderMark provider={p.provider} />
                <div>
                  <b>{p.label}</b>
                  <span>
                    {p.linked
                      ? `Linked${p.email ? " as " + p.email : ""}${
                          p.linked_at ? " on " + date(p.linked_at) : ""
                        }`
                      : (p.unsupported_reason ??
                        (p.available
                          ? "Not linked. Link it to sign in with this provider."
                          : "Not configured on this server."))}
                  </span>
                </div>
                <Status
                  value={p.linked ? "Linked" : p.available ? "Not linked" : "Unavailable"}
                  tone={p.linked ? "ok" : p.available ? "warn" : "neu"}
                />
                {p.linked ? (
                  <button
                    type="button"
                    className="btn"
                    aria-label={"Unlink " + p.label}
                    disabled={busy}
                    onClick={() => open(p, "unlink")}
                  >
                    Unlink
                  </button>
                ) : (
                  <button
                    type="button"
                    className="btn"
                    aria-label={"Link " + p.label}
                    disabled={busy || !p.available || !clientConfigured}
                    onClick={() => open(p, "link")}
                  >
                    Link
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </Panel>
      {pending && (
        <Panel
          title={`Confirm your password to ${pending.action} ${pending.provider.label}`}
          icon={ShieldCheck}
          description={
            pending.action === "link"
              ? "After your password is accepted, a provider sign-in window opens so the identity can be verified. Sign in there with " +
                (email ?? "this account's email address") +
                "; another address is refused."
              : "Unlinking ends every session that this provider started, including this one if you signed in with it."
          }
        >
          <form className="stack-v gap-sm" onSubmit={confirm}>
            {hasPassword ? (
              <div className="field">
                <label htmlFor="confirm-password">Account password</label>
                <input
                  id="confirm-password"
                  className="input"
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  disabled={busy}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>
            ) : (
              <p className="meta">
                This account has no QCOE password, so there is nothing to confirm here.
              </p>
            )}
            <div className="row gap-sm">
              <button
                className="btn primary"
                type="submit"
                disabled={busy || (hasPassword && !password)}
              >
                {busy && <span className="spin" aria-hidden />}
                {busy
                  ? "Working…"
                  : pending.action === "link"
                    ? "Link provider"
                    : "Unlink provider"}
              </button>
              <button
                type="button"
                className="btn"
                disabled={busy}
                onClick={() => {
                  setPending(null);
                  setPassword("");
                }}
              >
                Cancel
              </button>
            </div>
          </form>
        </Panel>
      )}
      <Panel title="Last successful sign-in" icon={KeyRound}>
        <p className="meta">
          {state
            ? `${lastLabel}${state.last_login_at ? " · " + date(state.last_login_at) : ""}`
            : "—"}
        </p>
      </Panel>
    </>
  );
}
