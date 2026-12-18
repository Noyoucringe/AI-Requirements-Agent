"""Generated applications for checking the autonomous explorer against functionality it has never seen.

Each seed picks the entity names, paths, labels and the order of the sections, and plants the
requested kinds of defect in some of them. Which section carries which defect is known only to the
harness: nothing here reaches the explorer or its model except the pages themselves and the approved
requirements, which describe intended behaviour and never mention a defect.
"""

import copy
import json
import random
from uuid import uuid4

from fastapi import Depends, Request
from pymongo import MongoClient
from starlette.responses import HTMLResponse, JSONResponse

from backend.app.access import Authorize
from backend.functional_testing.scenarios import PRIMARY_PROJECT

from ..support import CANDIDATE

# kind -> (page layout, the finding rules that count as detecting it)
KINDS = {
    "persist": ("form", ("persist",)),
    "duplicate": ("form", ("duplicate",)),
    "invalid": ("form", ("invalid",)),
    "rejected": ("form", ("rejected", "requirement")),
    "consistency": ("list", ("consistency",)),
    "scope": ("list", ("scope",)),
    "phantom": ("action", ("phantom",)),
    "state": ("action", ("requirement",)),
    "runtime": ("action", ("runtime",)),
    "server": ("action", ("server",)),
    # The requirement of a restricted section says what a refusal shows, so a page that does not refuse is
    # also reported against that requirement.
    "deny": ("restricted", ("deny", "permission", "requirement")),
    "permission": ("restricted", ("permission", "deny", "requirement")),
}
NOUNS = ("lantern", "harbor", "orchard", "kettle", "beacon", "meadow", "anvil", "saddle", "falcon", "pebble",
         "violin", "cellar", "glacier", "thimble", "marble", "parcel", "awning", "trellis", "summit", "dynamo",
         "garnet", "heron", "juniper", "mosaic")
ADJECTIVES = ("Northern", "Seasonal", "Reserved", "Standard", "Archived", "Portable", "Upper", "Central")
VERBS = (("close", "closed"), ("archive", "archived"), ("approve", "approved"), ("release", "released"))
ELSEWHERE = "PRJ-elsewhere"


def generate(seed, planted, healthy=()):
    """A JSON-serializable description. ``planted`` kinds are defective, ``healthy`` kinds are the same
    features working correctly."""
    rng = random.Random(seed)
    kinds = [(kind, True) for kind in planted] + [(kind, False) for kind in healthy]
    rng.shuffle(kinds)
    nouns = rng.sample(NOUNS, len(kinds))
    return {
        "seed": seed,
        "title": rng.choice(("Depot", "Workshop", "Station", "Registry")),
        "sections": [
            {"kind": kind, "defect": defect, "noun": noun, "verb": list(rng.choice(VERBS)),
             "adjective": rng.choice(ADJECTIVES)}
            for (kind, defect), noun in zip(kinds, nouns, strict=True)
        ],
    }


def words(section):
    noun = section["noun"]
    return noun, noun + "s", noun.capitalize(), (noun + "s").capitalize()


def behaviour(section):
    """What the section is meant to do, as an approved requirement: title, given, when, then."""
    noun, many, one, plural = words(section)
    verb, done = section["verb"]
    kind = section["kind"]
    page = f"the member is on the {plural} page"
    if kind in ("persist", "duplicate", "invalid"):
        return (f"Add a {noun}", page, f"the member submits a name and a quantity of at least 1 with \"Add {noun}\"",
                f"\"{one} added\" is shown and the {noun} is stored once")
    if kind == "rejected":
        return (f"Closed {noun} registration", f"{noun} registration is closed",
                f"the member selects \"Add {noun}\"", "\"Registration is closed\" is shown")
    if kind == "consistency":
        return (f"List {many}", page, f"the member opens the {plural} page",
                f"each {noun} is listed with its stored name")
    if kind == "scope":
        return (f"List own {many}", page, f"the member opens the {plural} page",
                f"only {many} of the member's project are listed")
    if kind == "phantom":
        return (f"Keep {noun} notes", page, f"the member selects \"Save {noun} notes\"",
                f"the notes are stored and \"{one} notes saved\" is shown")
    if kind == "state":
        return (f"{verb.capitalize()} a {noun}", f"a {noun} is open", f"the member selects \"{verb.capitalize()} {noun}\"",
                f"\"{one} {done}\" is shown")
    if kind == "runtime":
        return (f"{one} history", page, f"the member selects \"Show {noun} history\"", f"\"{one} history\" is shown")
    if kind == "server":
        return (f"Recount {many}", page, f"the member selects \"Recount {many}\"", f"\"{one} count updated\" is shown")
    button = f"View {noun} overview" if kind == "deny" else f"Archive old {many}"
    return (f"Only administrators: {button}", "only administrators may do this",
            f"a project member selects \"{button}\"", "\"You do not have access\" is shown")


def candidates(spec):
    """The mock extractor's requirements for these sections, seeded and approved by the real pipeline."""
    rows = {}
    for section in spec["sections"]:
        title, given, when, then = behaviour(section)
        template = copy.deepcopy(CANDIDATE["template"])
        template["story"]["i_want_to"] = {"value": title.lower(), "state": "stated", "note": ""}
        template["functional"][0]["behaviour"] = f"{title}: {then}."
        template["criteria"][0].update(title=title, given=given, when=when, then=then)
        rows[title] = dict(CANDIDATE, title=title, description=f"{title}. When {when}, {then}.", template=template)
    return rows


def records(cfg, spec):
    """The records each section starts with, inside the analyst's project except where stated."""
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as client:
        db = client[cfg.mongodb_database]
        project = db.projects.find_one({"name": PRIMARY_PROJECT})["project_id"]
        for section in spec["sections"]:
            noun, many = words(section)[:2]

            def row(name, project_id, order, noun=noun):
                return {noun + "_id": f"{noun[:3].upper()}-{uuid4().hex[:8]}", "name": name, "quantity": 5,
                        "status": "open", "project_id": project_id, "order": order}

            db[many].insert_one(row(f"{section['adjective']} {noun} reserve", project, 1))
            if section["kind"] == "scope":
                db[many].insert_one(row(f"Elsewhere {noun} reserve", ELSEWHERE, 2))


COMMON = """
const say = (role, text) => { document.querySelector(`[role=${role}]`).textContent = text; };
const clear = () => { say('status', ''); say('alert', ''); };
const list = (rows) => document.querySelector('ul').replaceChildren(
  ...rows.map((text) => Object.assign(document.createElement('li'), { textContent: text })));
async function send(url, body) {
  const session = await (await fetch('/api/auth/session')).json();
  const response = await fetch(url, { method: 'POST', body: JSON.stringify(body || {}),
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': session.csrf } });
  return { ok: response.ok, data: await response.json().catch(() => ({})) };
}
"""


def shell(heading, links, body, script=""):
    nav = " ".join(f'<a href="{href}">{text}</a>' for text, href in links)
    return (f'<!doctype html><html><head><title>{heading}</title></head><body>'
            f'<nav aria-label="Sections">{nav}</nav><main><h1>{heading}</h1>{body}'
            f'<p role="status"></p><p role="alert"></p><ul></ul></main>'
            f'<script>{COMMON}{script}</script></body></html>')


def render(section):
    noun, many, one, plural = words(section)
    verb, done = section["verb"]
    kind, broken = section["kind"], section["defect"]
    url = f"/api/bench/{many}"
    script = f"""
const url = {json.dumps(url)};
let rows = [];
async function load() {{ rows = await (await fetch(url)).json();
  list(rows.map((r) => `${{r.name}} · status: ${{r.status}} · quantity ${{r.quantity}}`)); }}
load();
"""
    layout = KINDS[kind][0]
    body = ""
    if layout == "form":
        body = (f'<form aria-label="New {noun}" novalidate>'
                f'<label>{one} name <input name="item" maxlength="60" required></label> '
                f'<label>Quantity <input name="quantity" type="number" min="1" required></label> '
                f'<button>Add {noun}</button></form>')
        accepted = "true" if broken and kind == "rejected" else "ok"  # the planted page ignores the status
        script += f"""
const form = document.forms[0];
form.onsubmit = async (event) => {{
  event.preventDefault(); clear();
  const name = form.elements.namedItem('item').value;
  const {{ ok, data }} = await send(url, {{ name, quantity: form.elements.namedItem('quantity').value }});
  if ({accepted}) {{ say('status', `{one} added: ${{name}}`); form.reset(); load(); }}
  else say('alert', data.detail || 'The {noun} could not be added.');
}};
"""
    elif layout == "list":
        body = f'<button id="act">Reload {many}</button>'
        script += "document.getElementById('act').onclick = () => { clear(); load(); };"
    elif kind == "state":
        body = f'<button id="act">{verb.capitalize()} {noun}</button>'
        script += f"""
document.getElementById('act').onclick = async () => {{
  clear();
  const {{ ok, data }} = await send(`${{url}}/${{rows[0].{noun}_id}}/{verb}`);
  if (!ok) return say('alert', 'The {noun} could not be changed.');
  say('status', data.status === '{done}' ? '{one} {done}' : `Status: ${{data.status}}`); load();
}};
"""
    elif kind == "phantom":
        body = f'<button id="act">Save {noun} notes</button>'
        sent = "const ok = true;" if broken else "const { ok } = await send(`${url}/notes`);"
        script += f"""
document.getElementById('act').onclick = async () => {{
  clear();
  {sent}
  if (ok) say('status', '{one} notes saved'); else say('alert', 'The notes could not be saved.');
}};
"""
    elif kind == "runtime":
        body = f'<button id="act">Show {noun} history</button>'
        missing = "rows.find((r) => r.status === 'none')" if broken else "rows[0]"
        script += f"""
document.getElementById('act').onclick = () => {{
  clear();
  const record = {missing};
  say('status', `{one} history: ${{record.name}} opened`);
}};
"""
    elif kind == "server":
        body = f'<button id="act">Recount {many}</button>'
        script += f"""
document.getElementById('act').onclick = async () => {{
  clear();
  const {{ ok, data }} = await send(`${{url}}/recount`);
  if (ok) say('status', `{one} count updated: ${{data.count}}`); else say('alert', 'The count could not run.');
}};
"""
    elif kind == "deny":
        body = f'<button id="act">View {noun} overview</button>'
        script += f"""
document.getElementById('act').onclick = async () => {{
  clear();
  const response = await fetch(`${{url}}/overview`);
  if (response.ok) say('status', `Total {many}: ${{(await response.json()).total}}`);
  else say('alert', 'You do not have access to the overview.');
}};
"""
    else:
        body = f'<button id="act">Archive old {many}</button>'
        script += f"""
document.getElementById('act').onclick = async () => {{
  clear();
  const {{ ok }} = await send(`${{url}}/archive`);
  if (ok) say('status', 'Old {many} archived'); else say('alert', 'You do not have access to archive {many}.');
}};
"""
    return shell(plural, [("Home", "/bench")], body, script)


def refusal(code, detail):
    return JSONResponse({"detail": detail}, status_code=code)


def section_routes(app, section, bypass):
    noun, many = words(section)[:2]
    verb, done = section["verb"]
    kind, broken = section["kind"], section["defect"]
    layout = KINDS[kind][0]
    base, key = f"/api/bench/{many}", noun + "_id"
    signed_in = [Depends(Authorize())]
    admin = [Depends(Authorize("settings.manage"))]
    page = render(section)

    @app.get(f"/bench/{many}")
    async def view():
        return HTMLResponse(page)

    @app.get(base, dependencies=signed_in)
    async def rows(request: Request):
        found = await request.app.state.store.db[many].find({}, {"_id": 0}).sort("order", 1).to_list()
        if kind == "scope" and not broken:
            found = [row for row in found if row.get("project_id") != ELSEWHERE]
        if kind == "consistency" and broken:
            found = [{**row, "name": row["name"][:10]} for row in found]
        return found

    if layout == "form":
        @app.post(base, dependencies=signed_in)
        async def add(request: Request):
            db = request.app.state.store.db
            body = await request.json()
            name = str(body.get("name", "")).strip()
            try:
                quantity = int(str(body.get("quantity", "")).strip())
            except ValueError:
                quantity = None
            if not (broken and kind == "invalid"):
                if not name or len(name) > 60:
                    return refusal(422, "Enter a name of up to 60 characters.")
                if quantity is None or quantity < 1:
                    return refusal(422, "Quantity must be at least 1.")
            if kind == "rejected":
                return refusal(409, "Registration is closed for this period.")
            if broken and kind == "persist":
                return JSONResponse({"saved": True})
            if name and await db[many].count_documents({"name": name}):
                return refusal(409, f"A {noun} with this name already exists.")
            for _ in range(2 if broken and kind == "duplicate" else 1):
                await db[many].insert_one({key: f"{noun[:3].upper()}-{uuid4().hex[:8]}", "name": name,
                                           "quantity": quantity, "status": "open", "order": 3})
            return JSONResponse({"saved": True}, status_code=201)
    elif kind == "state":
        @app.post(base + "/{item}/" + verb, dependencies=signed_in)
        async def change(item: str, request: Request):
            db = request.app.state.store.db
            if not broken:
                await db[many].update_one({key: item}, {"$set": {"status": done}})
            row = await db[many].find_one({key: item}, {"_id": 0}) or {}
            return {"status": row.get("status", "open")}
    elif kind == "phantom":
        @app.post(base + "/notes", dependencies=signed_in)
        async def notes(request: Request):
            await request.app.state.store.db[many].update_many({}, {"$set": {"noted": uuid4().hex[:8]}})
            return {"saved": True}
    elif kind == "server":
        @app.post(base + "/recount", dependencies=signed_in)
        async def recount(request: Request):
            if broken:
                return refusal(500, "The recount failed.")
            return {"count": await request.app.state.store.db[many].count_documents({})}
    elif kind == "deny":
        @app.get(base + "/overview", dependencies=admin)
        async def overview(request: Request):
            return {"total": await request.app.state.store.db[many].count_documents({})}

        if broken:
            bypass[("GET", base + "/overview")] = {"total": 1}
    elif kind == "permission":
        @app.post(base + "/archive", dependencies=admin)
        async def archive(request: Request):
            return {"archived": 0}

        if broken:
            bypass[("POST", base + "/archive")] = {"archived": 2}


def install(app, spec):
    """Add the generated pages and their API to the disposable application. Returns the first page."""
    bypass = {}
    links = [(words(s)[3], f"/bench/{words(s)[1]}") for s in spec["sections"]]

    @app.get("/bench")
    async def home():
        return HTMLResponse(shell(spec["title"] + " overview", links, "<p>Choose a section.</p>"))

    for section in spec["sections"]:
        section_routes(app, section, bypass)

    @app.middleware("http")
    async def unchecked(request, call_next):
        # A planted authorization defect: these answer before the permission is checked.
        answer = bypass.get((request.method, request.url.path))
        return JSONResponse(answer) if answer is not None else await call_next(request)

    return "/bench"
