import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  AlertTriangle,
  Check,
  CircleAlert,
  Info,
  LoaderCircle,
  X,
  type LucideIcon,
} from "lucide-react";
import { scoreTone, statusTone, titleCase } from "./api";

export function PageHeader({
  title,
  description,
  meta,
  actions,
}: {
  title: string;
  description?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className="ph">
      <div className="grow">
        <h1>{title}</h1>
        {description && <p>{description}</p>}
        {meta && <p className="row meta mt-sm">{meta}</p>}
      </div>
      {actions && <div className="acts">{actions}</div>}
    </header>
  );
}

export function Panel({
  title,
  description,
  icon: Icon,
  actions,
  children,
  className = "",
  bodyClass = "panel-b",
  id,
}: {
  title?: ReactNode;
  description?: ReactNode;
  icon?: LucideIcon;
  actions?: ReactNode;
  children?: ReactNode;
  className?: string;
  bodyClass?: string;
  id?: string;
}) {
  return (
    <section className={"panel " + className} aria-labelledby={id}>
      {title && (
        <div className="panel-h">
          {Icon && <Icon aria-hidden />}
          <div className="grow">
            <h2 className="ch" id={id}>
              {title}
            </h2>
            {description && <p className="meta">{description}</p>}
          </div>
          {actions}
        </div>
      )}
      {children !== undefined && <div className={bodyClass}>{children}</div>}
    </section>
  );
}

/** A status is never colour-only: a dot is always paired with its label. */
export function Status({ value, tone }: { value: string; tone?: string }) {
  return <span className={"st " + (tone ?? statusTone(value))}>{titleCase(value)}</span>;
}

export function Soon({ label = "Soon" }: { label?: string }) {
  return <span className="soon-tag">{label}</span>;
}

export function Empty({
  icon: Icon = Info,
  title,
  children,
  action,
}: {
  icon?: LucideIcon;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="empty">
      <span className="ei">
        <Icon aria-hidden />
      </span>
      <b>{title}</b>
      {children && <p>{children}</p>}
      {action && <div className="mt-sm">{action}</div>}
    </div>
  );
}

export function Note({
  tone,
  children,
  role,
}: {
  tone?: "warn" | "bad" | "info";
  children: ReactNode;
  role?: "alert" | "status";
}) {
  const Icon = tone === "bad" ? CircleAlert : tone === "warn" ? AlertTriangle : Info;
  return (
    <div className={"note " + (tone ?? "")} role={role}>
      <Icon aria-hidden />
      <div>{children}</div>
    </div>
  );
}

export function Spinner({ label }: { label?: string }) {
  return (
    <span className="row meta" role="status">
      <LoaderCircle className="ic" style={{ animation: "spin .8s linear infinite" }} aria-hidden />
      {label}
    </span>
  );
}

function useEscape(onClose: () => void) {
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onClose]);
}

export function Drawer({
  title,
  subtitle,
  wide = false,
  onClose,
  children,
  footer,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  wide?: boolean;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
}) {
  useEscape(onClose);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.focus();
  }, []);
  return (
    <>
      <button className="scrim" aria-label="Close panel" tabIndex={-1} onClick={onClose} />
      <div
        className={"drawer" + (wide ? " wide" : "")}
        role="dialog"
        aria-modal="true"
        aria-label={typeof title === "string" ? title : undefined}
        ref={ref}
        tabIndex={-1}
      >
        <div className="drawer-h">
          <div className="grow">
            <h2 className="sh">{title}</h2>
            {subtitle && <p className="meta">{subtitle}</p>}
          </div>
          <button className="iconbtn" aria-label="Close" onClick={onClose}>
            <X />
          </button>
        </div>
        <div className="drawer-b">{children}</div>
        {footer && <div className="drawer-f">{footer}</div>}
      </div>
    </>
  );
}

export function Confirm({
  title,
  children,
  confirm,
  danger = false,
  busy = false,
  disabled = false,
  onConfirm,
  onClose,
}: {
  title: string;
  children: ReactNode;
  confirm: string;
  danger?: boolean;
  busy?: boolean;
  /** Keeps the confirm button off until the dialog's own input is complete. */
  disabled?: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  useEscape(onClose);
  return (
    <>
      <button className="scrim" aria-label="Cancel" tabIndex={-1} onClick={onClose} />
      <div className="dialog" role="alertdialog" aria-modal="true" aria-label={title}>
        <div className="d-b stack-v gap-sm">
          <h2 className="sh">{title}</h2>
          <div className="t2">{children}</div>
        </div>
        <div className="d-f">
          <button className="btn" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button
            className={"btn " + (danger ? "danger-solid" : "primary")}
            onClick={onConfirm}
            disabled={busy || disabled}
            autoFocus={!disabled}
          >
            {busy && <span className="spin" aria-hidden />}
            {confirm}
          </button>
        </div>
      </div>
    </>
  );
}

/** Restrained linear indicator with the number and its band in text. */
export function AlignmentBar({ score, label }: { score: number | null; label?: string }) {
  const tone = scoreTone(score);
  return (
    <span className="alignment-bar" title="Heuristic Context Alignment Score">
      <span className={"bar " + tone} aria-hidden>
        <i style={{ width: (score ?? 0) + "%" }} />
      </span>
      <b>{score === null ? "--" : score}</b>
      {label && <span className="meta">{label}</span>}
    </span>
  );
}

export function ScorePill({ score }: { score: number | null }) {
  return (
    <span className={"score-pill " + scoreTone(score)} title="Context Alignment Score">
      {score === null ? "--" : score}
    </span>
  );
}

export function Toast({ message, onDone }: { message: string; onDone: () => void }) {
  useEffect(() => {
    const t = setTimeout(onDone, 3200);
    return () => clearTimeout(t);
  }, [onDone]);
  return (
    <div className="toast" role="status">
      <Check aria-hidden />
      <div>
        <b>{message}</b>
      </div>
    </div>
  );
}

export function useToast() {
  const [message, setMessage] = useState("");
  return {
    show: setMessage,
    node: message ? <Toast message={message} onDone={() => setMessage("")} /> : null,
  };
}

/** Module preview for capabilities that are planned but not implemented. */
export function ModulePreview({
  icon: Icon,
  title,
  purpose,
  scope,
  connection,
}: {
  icon: LucideIcon;
  title: string;
  purpose: string;
  scope: string[];
  connection: string;
}) {
  return (
    <section className="panel">
      <div className="mod-head">
        <div className="row">
          <span className="act-ic info">
            <Icon aria-hidden />
          </span>
          <h2 className="sh">{title}</h2>
          <Soon label="Planned capability" />
        </div>
        <p className="t2 mt-sm">{purpose}</p>
      </div>
      <div className="mod-cols">
        <div className="stack-v">
          <div>
            <h3 className="ch mb">Planned scope</h3>
            <ul className="check-list">
              {scope.map((s) => (
                <li key={s}>
                  <Check aria-hidden />
                  {s}
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3 className="ch mb">How it connects to Requirements Studio</h3>
            <p className="t2">{connection}</p>
          </div>
          <Note>
            This module is not implemented in this release. It shows no users, events,
            connections or metrics because none exist yet.
          </Note>
        </div>
        <div className="wire" aria-label="Layout preview, no data">
          <span className="w-bar" />
          <div className="w-row">
            <i />
            <i />
            <i />
          </div>
          <div className="w-tbl">
            {[0, 1, 2, 3].map((i) => (
              <div className="w-tr" key={i}>
                <i />
                <i />
                <i />
              </div>
            ))}
          </div>
          <span className="meta">Layout preview · no data</span>
        </div>
      </div>
    </section>
  );
}
