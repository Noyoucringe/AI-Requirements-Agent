import { useCallback, useEffect, useState } from "react";
import { Building2, Layers, Network } from "lucide-react";
import { api, errorMessage, json } from "../api";
import { Empty, Note, PageHeader, Panel, Spinner, Status } from "../ui";

type Item = { name: string; description?: string; status?: string };
type Structure = {
  organization: { organization_id: string; name: string; description?: string; status?: string };
  clients: (Item & { client_id: string })[];
  business_units: (Item & { business_unit_id: string })[];
  portfolios: (Item & { portfolio_id: string; project_count?: number; user_count?: number; owner_name?: string | null })[];
  can: { manage_structure: boolean; create_portfolio: boolean };
};

function NameForm({ label, onSave, busy }: { label: string; onSave: (name: string) => void; busy: boolean }) {
  const [name, setName] = useState("");
  const [missing, setMissing] = useState(false);
  return (
    <form
      className="row gap-sm"
      onSubmit={(e) => {
        e.preventDefault();
        if (!name.trim()) return setMissing(true);
        setMissing(false);
        onSave(name.trim());
      }}
    >
      <input
        className="input"
        aria-label={label}
        aria-invalid={missing}
        placeholder={label}
        value={name}
        onChange={(e) => {
          setName(e.target.value);
          setMissing(false);
        }}
      />
      <button className="btn primary" disabled={busy}>
        Add
      </button>
      {missing && (
        <span className="meta" role="alert">
          Enter a name first.
        </span>
      )}
    </form>
  );
}

/** The organization, its customers, business units and portfolios the caller may see. */
export function OrganizationStructure({ title = "Organization structure" }: { title?: string }) {
  const [data, setData] = useState<Structure | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  const load = useCallback(() => {
    setError("");
    api<Structure>("/organization/structure")
      .then(setData)
      .catch((e) => setError(errorMessage(e)));
  }, []);
  useEffect(load, [load]);

  async function add(path: string, name: string, done: string) {
    setBusy(true);
    setError("");
    try {
      await api(path, json({ name, description: "" }));
      setNotice(done);
      load();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title={title}
        description="The organization, its customers and business units, and the portfolios you may see."
      />
      {notice && <Note role="status">{notice}</Note>}
      {error && (
        <Note tone="bad" role="alert">
          {error}{" "}
          <button className="btn ghost" onClick={load}>
            Retry
          </button>
        </Note>
      )}
      {!data && !error && <Spinner label="Loading structure" />}
      {data && (
        <>
          <Panel title={data.organization.name} description={data.organization.description || "Organization"} icon={Network}>
            <Status value={data.organization.status ?? "active"} />
          </Panel>
          <div className="cc-grid">
            <Panel title={`Customers (${data.clients.length})`} icon={Building2}>
              {data.clients.length === 0 ? <Empty title="No customers yet" /> : <ul className="act-list">{data.clients.map((c) => <li key={c.client_id}><div className="grow"><p className="act-t">{c.name}</p></div><Status value={c.status ?? "active"} /></li>)}</ul>}
              {data.can.manage_structure && (
                <NameForm label="New customer name" busy={busy} onSave={(n) => add("/organization/clients", n, `Customer "${n}" added.`)} />
              )}
            </Panel>
            <Panel title={`Business units (${data.business_units.length})`} icon={Network}>
              {data.business_units.length === 0 ? <Empty title="No business units yet" /> : <ul className="act-list">{data.business_units.map((c) => <li key={c.business_unit_id}><div className="grow"><p className="act-t">{c.name}</p></div><Status value={c.status ?? "active"} /></li>)}</ul>}
              {data.can.manage_structure && (
                <NameForm label="New business unit name" busy={busy} onSave={(n) => add("/organization/business-units", n, `Business unit "${n}" added.`)} />
              )}
            </Panel>
          </div>
          <Panel title={`Portfolios (${data.portfolios.length})`} icon={Layers}>
            {data.portfolios.length === 0 ? (
              <Empty title="No portfolios in your scope" />
            ) : (
              <ul className="act-list">
                {data.portfolios.map((p) => (
                  <li key={p.portfolio_id}>
                    <div className="grow">
                      <p className="act-t">{p.name}</p>
                      <p className="meta">
                        Owner: {p.owner_name ?? "unassigned"}
                        {p.project_count !== undefined ? ` · ${p.project_count} ${p.project_count === 1 ? "project" : "projects"}` : ""}
                        {p.user_count !== undefined ? ` · ${p.user_count} ${p.user_count === 1 ? "person" : "people"}` : ""}
                      </p>
                    </div>
                    <Status value={p.status ?? "active"} />
                  </li>
                ))}
              </ul>
            )}
            {data.can.create_portfolio && (
              <NameForm label="New portfolio name" busy={busy} onSave={(n) => add("/organization/portfolios", n, `Portfolio "${n}" added.`)} />
            )}
          </Panel>
        </>
      )}
    </>
  );
}
