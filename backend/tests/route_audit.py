"""Find API routes that declare no authorization guard, across every included router.

FastAPI versions differ in how ``include_router`` is represented: older releases copy the routes
into ``app.routes``, newer ones keep an ``_IncludedRouter`` wrapper whose routes are only visible
through ``original_router``. This walk handles both, recurses into nested routers and mounts, and
counts dependencies declared on the route, on its router and at include time.
"""

from fastapi.routing import APIRoute

from backend.app import access


def iter_api_routes(routes, inherited=(), prefix=""):
    """Yield (route, dependencies inherited from its routers, full path)."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield route, tuple(inherited), prefix + route.path
            continue
        context = getattr(route, "include_context", None)
        extra = list(inherited) + list(getattr(context, "dependencies", None) or ())
        inner = getattr(route, "original_router", None) or getattr(route, "router", None) or route
        extra += list(getattr(inner, "dependencies", None) or ())
        nested = getattr(inner, "routes", None)
        if nested is not None and nested is not routes:
            yield from iter_api_routes(nested, extra, prefix + (getattr(context, "prefix", "") or ""))


def _calls(dependant):
    for dep in dependant.dependencies:
        yield dep.call
        yield from _calls(dep)


def guards_of(route, inherited=()):
    pools = list(_calls(route.dependant))
    for dep in (*getattr(route, "dependencies", ()), *inherited):
        pools.append(getattr(dep, "dependency", dep))
    unique = {}
    for call in pools:
        if getattr(call, "guarded", False):
            unique[id(call)] = call
    return list(unique.values())


def api_routes(app):
    return [(r, i, path) for r, i, path in iter_api_routes(app.routes) if path.startswith("/api")]


def unguarded(app):
    """Sorted ``METHOD path`` strings of API routes with no Authorize or ProjectAccess guard."""
    out = []
    for route, inherited, path in api_routes(app):
        if not guards_of(route, inherited):
            out.extend(f"{method} {path}" for method in sorted(route.methods))
    return sorted(out)


def describe(app):
    """``METHOD path -> guard`` for every API route, for documentation and review."""
    rows = []
    for route, inherited, path in api_routes(app):
        names = []
        for guard in guards_of(route, inherited):
            if isinstance(guard, access.ProjectAccess):
                names.append(f"project:{guard.permission}")
            else:
                names.append(guard.permission or ("member" if guard.member else "signed-in"))
        for method in sorted(route.methods):
            rows.append((f"{method} {path}", ",".join(sorted(names)) or "none"))
    return sorted(rows)
