import { StrictMode, useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  ChevronDown,
  ChevronsLeft,
  ChevronsRight,
  FileText,
  Folder,
  FolderTree,
  HelpCircle,
  LayoutDashboard,
  Lock,
  LogOut,
  Menu,
  Moon,
  Network,
  Plug,
  Settings2,
  ShieldCheck,
  Sun,
  Users,
  type LucideIcon,
} from "lucide-react";
import {
  api,
  errorMessage,
  setCsrf,
  type AuthState,
  type Workspace,
  type Page,
  type Prefs,
} from "./api";
import { canOffer, permissionsOf, projectHomes, projectIdsForRole, useAccessMe, type AccessMe } from "./access/model";
import { PendingAccess } from "./access/PendingAccess";
import {
  ArrivalToast,
  FUNCTIONAL_NOTICES,
  NotificationBell,
  mergeNotifications,
  useNotifications,
  type NotificationRow,
} from "./notifications/Notifications";
import { ACCOUNT_KEY, forgetPreviousAccount } from "./access/session";
import { parseHash, resolveRoute, toHash, type Route } from "./access/route";
import { Logo, LogoMark } from "./Brand";
import { WorkspacePage } from "./layouts/WorkspacePage";
import { WorkspaceSidebar } from "./layouts/WorkspaceSidebar";
import { ControlCenter } from "./ControlCenter";
import { Generate } from "./Generate";
import { Help } from "./Help";
import { History } from "./History";
import { Login } from "./Login";
import { Previews } from "./Modules";
import { emptyContext, Projects, useCatalog, type Context } from "./Projects";
import { Review } from "./Review";
import { Settings } from "./Settings";
import { AccountSecurity } from "./AccountSecurity";
import { Confirm, Note, Toast } from "./ui";
import "./qcoe.css";
import "./styles.css";

type NavItem = { page: Page; label: string; icon: LucideIcon; soon?: boolean };
const studio: { page: Page; label: string }[] = [
  { page: "generate", label: "Generate Requirements" },
  { page: "review", label: "Review Requirements" },
  { page: "approved", label: "Approved Requirements" },
  { page: "rejected", label: "Rejected Requirements" },
  { page: "history", label: "Analysis History" },
];
const admin: NavItem[] = [
  { page: "org", label: "Organization Structure", icon: Network, soon: true },
  { page: "users", label: "Users & Roles", icon: Users, soon: true },
  { page: "integrations", label: "Enterprise Integrations", icon: Plug, soon: true },
  { page: "governance", label: "Governance & AI Policies", icon: ShieldCheck, soon: true },
  { page: "security", label: "Security & Audit", icon: Lock, soon: true },
];
const titles: Record<Page, string> = {
  control: "Control Center",
  projects: "Projects",
  generate: "Generate Requirements",
  review: "Review Requirements",
  approved: "Approved Requirements",
  rejected: "Rejected Requirements",
  history: "Analysis History",
  settings: "AI Settings",
  org: "Organization Structure",
  users: "Users & Roles",
  integrations: "Enterprise Integrations",
  governance: "Governance & AI Policies",
  security: "Security & Audit",
  account: "Account & Security",
  help: "Help & documentation",
};
const inStudio = (p: Page | "workspace") => studio.some((s) => s.page === p);

function initials(name: string) {
  return (
    name
      .split(/[\s._-]+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((w) => w[0]?.toUpperCase())
      .join("") || "U"
  );
}

/**
 * Decide what an account may see before any workspace exists. Only an approved role with a
 * workspace gets past here; a new account sees the waiting page, and an account whose access
 * cannot be read at all sees an error, never a guess.
 */
function Shell({ auth, onSignOut }: { auth: AuthState; onSignOut: () => void }) {
  const access = useAccessMe();
  const me = access.me;
  const [granted, setGranted] = useState("");
  const blocked = !!me?.access && me.access.state !== "active";
  if (blocked && me)
    return (
      <>
        <PendingAccess
          me={me}
          onSignOut={onSignOut}
          onStatus={(next) => {
            const opened = next.access?.state === "active" && next.workspaces.length > 0;
            access.apply(next);
            if (opened) setGranted("Your access has been granted. Opening your workspace.");
          }}
        />
        {granted && <Toast message={granted} onDone={() => setGranted("")} />}
      </>
    );
  if (!me && access.error && auth.enforced)
    return (
      <div className="app">
        <main className="pending">
          <div className="pending-card">
            <Note tone="bad" role="alert">
              Your access could not be loaded: {access.error}
            </Note>
            <div className="row gap-sm pending-actions">
              <button className="btn" onClick={access.reload}>
                Retry
              </button>
              <button className="btn ghost" onClick={onSignOut}>
                Sign out
              </button>
            </div>
          </div>
        </main>
      </div>
    );
  if (!me && access.loading && auth.enforced)
    return (
      <div className="app">
        <div className="boot" role="status">
          Loading your access…
        </div>
      </div>
    );
  return (
    <AppShell
      auth={auth}
      onSignOut={onSignOut}
      access={access}
      notice={granted}
      clearNotice={() => setGranted("")}
    />
  );
}

function AppShell({
  auth,
  onSignOut,
  access,
  notice,
  clearNotice,
}: {
  auth: AuthState;
  onSignOut: () => void;
  access: { me: AccessMe | null; error: string; loading: boolean; reload: () => void };
  notice: string;
  clearNotice: () => void;
}) {
  const [legacyPage, setPage] = useState<Page>("control");
  const me = access.me;
  // Workspaces come from the server's answer; a role named in the address is only a request.
  const workspaceMode = !!me && me.workspaces.length > 0;
  const [route, setRoute] = useState<Route | null>(() => parseHash(window.location.hash));
  useEffect(() => {
    const onHash = () => setRoute(parseHash(window.location.hash));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  // The address, remembered project and open analysis belong to whoever last used this browser.
  // For a different account they are dropped, so one person's route never reaches the next. This
  // clears state only: the route guard still validates whatever address is requested afterwards.
  const mine = me?.account.account_id ?? null;
  const sameAccount = !!mine && localStorage.getItem(ACCOUNT_KEY) === mine;
  const resolved = workspaceMode && me ? resolveRoute(me, sameAccount ? route : null) : null;
  const pageDef = resolved?.def.pages.find((p) => p.key === resolved.page);
  const held = permissionsOf(me, resolved?.role ?? "");
  // What this screen may offer: only what the workspace's role holds. Outside a workspace (local
  // mode) nothing limits it, and the server still decides every request.
  const can = canOffer(held, !!resolved);
  // Where a new project may go, from the same answer: portfolios where projects.create is held.
  const homes = projectHomes(me);
  const scopedIds = projectIdsForRole(me, resolved?.role ?? "");
  const page: Page | "workspace" = resolved ? (pageDef?.native ?? "workspace") : legacyPage;
  useEffect(() => {
    if (resolved && toHash(resolved) !== window.location.hash) window.history.replaceState(null, "", toHash(resolved));
  }, [resolved?.role, resolved?.page]); // eslint-disable-line react-hooks/exhaustive-deps
  const [sid, setSid] = useState("");
  // The active project survives a reload; only its identifier is stored, never record content.
  const [ctx, setCtx] = useState<Context>(() => ({
    ...emptyContext,
    project_id: localStorage.getItem("studio-project") ?? "",
  }));
  useEffect(() => {
    if (ctx.project_id) localStorage.setItem("studio-project", ctx.project_id);
    else localStorage.removeItem("studio-project");
  }, [ctx.project_id]);
  // One active project for every page. Switching projects clears the selected analysis so no
  // page can show a previous project's session.
  const setContext = (next: Context) => {
    if (next.project_id !== ctx.project_id) setSid("");
    setCtx(next);
  };
  useEffect(() => {
    if (!mine || localStorage.getItem(ACCOUNT_KEY) === mine) return;
    forgetPreviousAccount();
    localStorage.setItem(ACCOUNT_KEY, mine);
    setRoute(null);
    setSid("");
    setCtx(emptyContext);
  }, [mine]);
  const [assignFor, setAssignFor] = useState("");
  const canAssign = held.has("organization_users.create");
  const notifications = useNotifications(canAssign && !!mine, mine ?? "");
  // Requests for functional testing access, and what became of them, for anyone who has a role.
  const hintsFunctional = held.has("functional_tests.discover");
  const functionalNotices = useNotifications(hintsFunctional && !!mine, mine ?? "", FUNCTIONAL_NOTICES);
  const notifier = {
    enabled: canAssign || hintsFunctional,
    list: mergeNotifications(notifications.list, functionalNotices.list),
    error: notifications.error || functionalNotices.error,
    refresh: () => {
      notifications.refresh();
      functionalNotices.refresh();
    },
  };
  const arrival = notifications.fresh ?? functionalNotices.fresh;
  const dismissArrival = () => {
    notifications.dismiss();
    functionalNotices.dismiss();
  };
  const [prefs, setPrefs] = useState<Prefs | null>(null);
  const [warn, setWarn] = useState("");
  const [busyGenerate, setBusyGenerate] = useState(false);
  const [collapsed, setCollapsed] = useState(
    () => localStorage.getItem("studio-nav") === "collapsed",
  );
  const [navOpen, setNavOpen] = useState(false);
  const [studioOpen, setStudioOpen] = useState(true);
  const [menu, setMenu] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const [theme, setTheme] = useState(() => localStorage.getItem("studio-theme") ?? "light");
  const [org, setOrg] = useState<Workspace | null>(null);
  useEffect(() => {
    api<Workspace>("/workspace")
      .then(setOrg)
      .catch(() => setOrg(null));
  }, []);
  const { catalog, loading: catalogLoading, error: catalogError } = useCatalog();
  // A remembered project that no longer exists (for example after a workspace reset) is dropped.
  // Checked once, on the first catalog load, so a project created later is never dropped.
  const [restoredChecked, setRestoredChecked] = useState(false);
  useEffect(() => {
    if (restoredChecked || catalogLoading || catalogError) return;
    setRestoredChecked(true);
    if (ctx.project_id && !catalog.projects.some((p) => p.project_id === ctx.project_id)) {
      setSid("");
      setCtx(emptyContext);
    }
  }, [restoredChecked, catalog, catalogLoading, catalogError, ctx.project_id]);
  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("studio-theme", theme);
  }, [theme]);
  useEffect(() => {
    localStorage.setItem("studio-nav", collapsed ? "collapsed" : "expanded");
  }, [collapsed]);
  const loadPrefs = useCallback(() => {
    api<Prefs>("/settings")
      .then((p) => {
        setPrefs(p);
        setWarn("");
      })
      .catch((e) => setWarn(errorMessage(e)));
  }, []);
  useEffect(loadPrefs, [loadPrefs]);

  function openWorkspacePage(key: string) {
    if (!resolved) return;
    const next: Route = { role: resolved.role, page: key };
    window.history.pushState(null, "", toHash(next));
    setRoute(next);
    setNavOpen(false);
    setMenu(false);
    window.scrollTo({ top: 0 });
  }
  function go(next: Page) {
    if (resolved) {
      // A screen outside this workspace is not reachable from it, whatever a page asks for.
      const target = resolved.def.pages.find((p) => p.native === next && !p.locked);
      if (target) openWorkspacePage(target.key);
      return;
    }
    setPage(next);
    setNavOpen(false);
    setMenu(false);
    if (inStudio(next)) setStudioOpen(true);
    window.scrollTo({ top: 0 });
  }
  const project = catalog.projects.find((p) => p.project_id === ctx.project_id);
  const feature = catalog.features.find((f) => f.feature_id === ctx.feature_id);
  const release = catalog.releases.find((r) => r.release_id === ctx.release_id);
  const name = auth.account?.name ?? "Local workspace";
  const crumbs = resolved
    ? [resolved.def.label, pageDef?.label ?? ""].filter(Boolean)
    : page === "workspace"
      ? []
      : inStudio(page)
    ? ["Requirements Studio", titles[page as Page]]
    : admin.some((a) => a.page === page)
      ? ["Administration", titles[page as Page]]
      : page === "settings" || page === "account"
        ? ["Settings", titles[page as Page]]
        : [titles[page as Page]];

  function navItem({ page: target, label, icon: Icon, soon }: NavItem) {
    return (
      <button
        key={target}
        className={"ni" + (page === target ? " on" : "") + (soon ? " dim" : "")}
        aria-current={page === target ? "page" : undefined}
        title={label}
        onClick={() => go(target)}
      >
        <Icon aria-hidden />
        <span className="lbl">{label}</span>
        {soon && <span className="soon">Soon</span>}
      </button>
    );
  }

  return (
    <div className={"app" + (theme === "dark" ? " dark" : "") + (collapsed ? " collapsed" : "") + (navOpen ? " navopen" : "")}>
      <button className="nav-scrim" aria-label="Close navigation" onClick={() => setNavOpen(false)} />
      <aside className="side" aria-label="Main navigation">
        <button className="wm" onClick={() => go("control")} aria-label="QCOE Control Center">
          <Logo surface="dark" height={26} className="wm-logo" />
          <LogoMark className="wm-markimg" />
          <span className="wm-prod">QCOE</span>
        </button>
        <div className="org" title={org?.description || "Workspace organization"} aria-label="Workspace organization">
          <span className="org-badge" aria-hidden>
            {org ? initials(org.name) : "—"}
          </span>
          <span className="org-meta">
            <b>{org?.name ?? "Loading workspace…"}</b>
            <span>{resolved ? resolved.def.label : "Local workspace"}</span>
          </span>
        </div>
        <nav className="nav">
          {resolved ? (
            <WorkspaceSidebar def={resolved.def} held={held} current={resolved.page} onOpen={openWorkspacePage} />
          ) : (
            <>
          <div className="grp-title">Workspace</div>
          {navItem({ page: "control", label: "Control Center", icon: LayoutDashboard })}
          {navItem({ page: "projects", label: "Projects", icon: Folder })}
          <button
            className={"ni" + (inStudio(page) && collapsed ? " on" : "")}
            aria-expanded={studioOpen}
            title={collapsed ? "Requirements Studio" : undefined}
            onClick={() => (collapsed ? go("generate") : setStudioOpen(!studioOpen))}
          >
            <FileText aria-hidden />
            <span className="lbl">Requirements Studio</span>
            <ChevronDown className={"chev lbl" + (studioOpen ? " open" : "")} aria-hidden />
          </button>
          {studioOpen && (
            <div className="sub">
              {studio.map((s) => (
                <button
                  key={s.page}
                  className={"ni" + (page === s.page ? " on" : "")}
                  aria-current={page === s.page ? "page" : undefined}
                  onClick={() => go(s.page)}
                >
                  <span className="lbl">{s.label}</span>
                </button>
              ))}
            </div>
          )}
          <div className="grp-title">
            Administration <span className="grp-soon">Coming soon</span>
          </div>
          {admin.map(navItem)}
          <div className="grp-title">Configuration</div>
          {navItem({ page: "settings", label: "Settings", icon: Settings2 })}
            </>
          )}
        </nav>
        <div className="side-foot">
          <button
            className="ni hide-sm"
            onClick={() => setCollapsed(!collapsed)}
            aria-label={collapsed ? "Expand navigation" : "Collapse navigation"}
          >
            {collapsed ? <ChevronsRight aria-hidden /> : <ChevronsLeft aria-hidden />}
            <span className="lbl">Collapse navigation</span>
          </button>
          {navItem({ page: "help", label: "Help & documentation", icon: HelpCircle })}
        </div>
      </aside>
      <div className="main">
        <header className="top">
          <button className="iconbtn menu-btn" aria-label="Open navigation" onClick={() => setNavOpen(true)}>
            <Menu />
          </button>
          <nav className="crumbs" aria-label="Breadcrumb">
            {crumbs.map((c, i) => (
              <span key={c} className="row gap-sm">
                {i > 0 && <span className="sep">/</span>}
                {i === crumbs.length - 1 ? <b>{c}</b> : <span>{c}</span>}
              </span>
            ))}
          </nav>
          {resolved && <span className="meta workspace-label" aria-label="Workspace">{resolved.def.label}</span>}
          {project && (
            <span className="ctx-chip hide-sm" title="Current workspace context">
              <FolderTree aria-hidden />
              {[project.name, feature?.name, release?.name].filter(Boolean).join(" · ")}
            </span>
          )}
          {notifier.enabled ? (
            <NotificationBell
              list={notifier.list}
              error={notifier.error}
              onChanged={notifier.refresh}
              onAssign={(n: NotificationRow) => {
                setAssignFor(n.target_account_id ?? "");
                openWorkspacePage("pending");
              }}
              onReview={() => openWorkspacePage("functional")}
            />
          ) : null}
          <button
            className="iconbtn"
            aria-label={theme === "dark" ? "Switch to light theme" : "Switch to dark theme"}
            onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
          >
            {theme === "dark" ? <Sun /> : <Moon />}
          </button>
          <div className="profile">
            <button
              className="av light"
              aria-label="Profile menu"
              aria-expanded={menu}
              aria-haspopup="menu"
              onClick={() => setMenu(!menu)}
            >
              {initials(name)}
            </button>
            {menu && (
              <div className="popover" role="menu" onKeyDown={(e) => e.key === "Escape" && setMenu(false)}>
                <div className="pi" style={{ cursor: "default" }}>
                  <span>
                    <b>{name}</b>
                    <br />
                    <span className="meta">{auth.account?.email ?? "Local workspace"}</span>
                  </span>
                </div>
                <hr />
                <button className="pi" role="menuitem" onClick={() => go("account")}>
                  <ShieldCheck aria-hidden />
                  Account & Security
                </button>
                <button className="pi" role="menuitem" onClick={() => go("settings")}>
                  <Settings2 aria-hidden />
                  AI Settings
                </button>
                <button className="pi" role="menuitem" onClick={() => go("help")}>
                  <HelpCircle aria-hidden />
                  Help & documentation
                </button>
                {auth.enforced && (
                  <button className="pi" role="menuitem" onClick={() => { setMenu(false); setLeaving(true); }}>
                    <LogOut aria-hidden />
                    Sign out
                  </button>
                )}
              </div>
            )}
          </div>
        </header>
        <main className="content" id="main">
          {warn && (
            <div className="mb">
              <Note tone="warn" role="alert">
                {warn}
              </Note>
            </div>
          )}
          {resolved?.denied && (
            <div className="mb">
              <Note tone="warn" role="status">
                {resolved.denied === "workspace"
                  ? "You do not hold that workspace, so your own workspace is shown."
                  : "You do not have access to that page, so your workspace home is shown."}
              </Note>
            </div>
          )}
          {access.error && !me && (
            <div className="mb">
              <Note tone="bad" role="alert">
                Your access could not be loaded: {access.error}{" "}
                <button type="button" className="btn sm" onClick={access.reload}>
                  Retry
                </button>
              </Note>
            </div>
          )}
          {page === "workspace" && resolved && pageDef && me && (
            <WorkspacePage
              def={resolved.def}
              page={pageDef}
              held={held}
              dashboard={{
                me,
                // A workspace's figures cover only the projects its own role reaches.
                catalog: { ...catalog, projects: catalog.projects.filter((x) => scopedIds.has(x.project_id)) },
                catalogError,
                catalogLoading,
                go: openWorkspacePage,
                assignFor,
                clearAssign: () => setAssignFor(""),
              }}
            />
          )}
          {page === "control" && (
            <ControlCenter
              can={can}
              go={go}
              openProject={(id) => {
                setContext({ ...emptyContext, project_id: id });
                go("projects");
              }}
              startIn={(c) => {
                setContext(c);
                go("generate");
              }}
            />
          )}
          {page === "projects" && (
            <Projects
              content={!resolved || held.has("requirements.read")}
              can={can}
              homes={homes}
              selected={ctx.project_id}
              onSelect={(id) => setContext(id === ctx.project_id ? ctx : { ...emptyContext, project_id: id })}
              onRemoved={(kind, id) =>
                setCtx((c) => {
                  const key = kind === "features" ? "feature_id" : "release_id";
                  return c[key] === id ? { ...c, [key]: "" } : c;
                })
              }
              onGenerate={(c) => {
                setContext(c);
                go("generate");
              }}
              onReview={(c, session) => {
                setContext(c);
                setSid(session ?? "");
                go("review");
              }}
            />
          )}
          {/* Generate stays mounted so recordings, sources and running analyses survive navigation. */}
          <div hidden={page !== "generate"} {...(page !== "generate" && resolved && !resolved.def.pages.some((x) => x.native === "generate") ? { "data-unavailable": true } : {})}>
            <Generate
              prefs={prefs}
              context={ctx}
              onContext={setContext}
              onBusy={setBusyGenerate}
              onReview={(id) => {
                setSid(id);
                go("review");
              }}
              onSettings={() => go("settings")}
              onCreateProject={() => go("projects")}
              can={can}
              homes={homes}
            />
          </div>
          {(page === "review" || page === "approved" || page === "rejected") && (
            <Review
              key={page + ":" + ctx.project_id}
              approved={page === "approved"}
              rejected={page === "rejected"}
              sid={sid}
              setSid={setSid}
              context={ctx}
              onContext={setContext}
              can={can}
            />
          )}
          {page === "history" && (
            <History
              key={ctx.project_id}
              context={ctx}
              onContext={setContext}
              onReview={(id) => {
                setSid(id);
                go("review");
              }}
            />
          )}
          {page === "settings" && <Settings prefs={prefs} save={setPrefs} />}
          {page === "account" && (
            <AccountSecurity
              email={auth.account?.email}
              name={auth.account?.name}
              hasPassword={auth.account?.has_password !== false}
            />
          )}
          {page === "help" && <Help />}
          {page !== "workspace" && <Previews page={page} />}
        </main>
      </div>
      {notice && <Toast message={notice} onDone={clearNotice} />}
      {notifier.enabled && arrival && (
        <ArrivalToast
          row={arrival}
          onClose={dismissArrival}
          onOpen={() => {
            const functional = arrival.notification_type.startsWith("functional_access");
            if (!functional) setAssignFor(arrival.target_account_id ?? "");
            dismissArrival();
            openWorkspacePage(functional ? "functional" : "pending");
          }}
        />
      )}
      {leaving && (
        <Confirm
          title="Sign out?"
          confirm="Sign out"
          onClose={() => setLeaving(false)}
          onConfirm={() => {
            setLeaving(false);
            onSignOut();
          }}
        >
          {busyGenerate
            ? "An analysis or recording is in progress in this browser. Signing out discards unsent sources and recordings. Analyses already submitted continue on the server."
            : "Your session will end on this device."}
        </Confirm>
      )}
    </div>
  );
}

/** Local keys that hold one account's workspace state. */
const SCOPED = ["studio-project"];

/**
 * Drop every trace of the previous account's workspace when the signed-in account changes.
 *
 * Browser storage is shared by whoever uses this browser, so a stale project identifier from
 * another account must never survive a switch, even though the server would refuse it anyway.
 */
function useAccountScope(loaded: boolean, email: string | null) {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    // Until the session answer arrives the account is unknown, not absent. Acting on the
    // unknown state would wipe the signed-in account's own project on every reload.
    if (!loaded) return;
    const previous = localStorage.getItem("studio-account");
    if (previous !== (email ?? null)) {
      for (const key of SCOPED) localStorage.removeItem(key);
      if (email) localStorage.setItem("studio-account", email);
      else localStorage.removeItem("studio-account");
    }
    setReady(true);
  }, [loaded, email]);
  return ready;
}

function Root() {
  const [auth, setAuth] = useState<AuthState | null>(null);
  const [error, setError] = useState("");
  const check = useCallback(() => {
    api<AuthState>("/auth/session")
      .then((s) => {
        setCsrf(s.csrf);
        setAuth(s);
        setError("");
      })
      .catch((e) => setError(errorMessage(e)));
  }, []);
  useEffect(check, [check]);
  useEffect(() => {
    const expired = () => {
      setCsrf(null);
      setAuth((a) =>
        a?.enforced
          ? { authenticated: false, enforced: true, configured: true, federated: a.federated }
          : a,
      );
    };
    window.addEventListener("auth-required", expired);
    return () => window.removeEventListener("auth-required", expired);
  }, []);
  const scoped = useAccountScope(auth !== null, auth?.account?.email ?? null);
  const theme = localStorage.getItem("studio-theme") === "dark" ? " dark" : "";
  if (!auth || !scoped)
    return (
      <div className={"app" + theme}>
        <div className="boot" role="status">
          {error ? (
            <Note tone="bad" role="alert">
              {error}
            </Note>
          ) : (
            "Loading QCOE…"
          )}
        </div>
      </div>
    );
  if (auth.enforced && !auth.authenticated)
    return (
      <div className="app">
        <Login
          configured={auth.configured !== false}
          federated={auth.federated}
          onSignedIn={(s) => {
            setCsrf(s.csrf);
            setAuth(s);
          }}
        />
      </div>
    );
  return (
    <Shell
      key={auth.account?.email ?? "anonymous"}
      auth={auth}
      onSignOut={() => {
        api("/auth/logout", { method: "POST" })
          .catch(() => undefined)
          .finally(() => {
            forgetPreviousAccount();
            localStorage.removeItem(ACCOUNT_KEY);
            setCsrf(null);
            setAuth((a) => ({
              authenticated: false,
              enforced: true,
              configured: true,
              federated: a?.federated,
            }));
          });
      }}
    />
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Root />
  </StrictMode>,
);
