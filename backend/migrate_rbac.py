"""Operator-only migration of an existing workspace to role-based access. Dry run unless told otherwise.

    python -m backend.migrate_rbac --super-user you@company.com
        dry run: show exactly which memberships would be created
    python -m backend.migrate_rbac --apply --confirm DATABASE --backup-dir DIR --super-user you@company.com
        write a verified backup, then apply the mapping (idempotent)

Only accounts named with --super-user become Organization Super Users, with administrative
authority and, through the role preset, every permission. Every other legacy administrator becomes a view-only
Organization User and is listed for review. Anyone who owns a project, administrator or member,
keeps exactly an owner's access to that project through a project-scoped membership. Pass
--grant-content EMAIL (also named with --super-user) only to add explicit organization-wide content
permissions to a bootstrap account. See docs/DATABASE_OPERATIONS.md. Stop the application
first: applying takes the same lock as the API worker.
"""

import argparse
import asyncio
import sys

from pymongo import AsyncMongoClient, MongoClient
from pymongo.uri_parser import parse_uri

from .app import schema
from .app.catalog import migrate as migrate_context
from .app.config import settings
from .app.integrity import check
from .app.models import Problem
from .app.rbac import migration
from .reset_workspace import Refused, backup, ensure_local, ensure_name, lock_for


async def run(uri, name, cfg, super_users, dry_run, grant_content=()):
    client = AsyncMongoClient(uri, tz_aware=True)
    try:
        db = client[name]
        if dry_run:
            org = await db.organizations.find_one({"status": "active"}, sort=[("created_at", 1)])
            if not org:
                raise Refused("The workspace has not been initialized. Start the application once first.")
            return await migration.apply(db, org["organization_id"], super_users, dry_run=True, grant_content=grant_content), None
        org, _ = await schema.initialize(db, cfg, migrate_context)
        report = await migration.apply(db, org["organization_id"], super_users, grant_content=grant_content)
        return report, await check(db)
    finally:
        await client.close()


def show(report):
    """Print the summary, then what each existing account keeps, gains and loses."""
    summary = {k: v for k, v in report.items() if k != "accounts"}
    print(summary)
    for row in report.get("accounts", []):
        print(f"\n{row['email']}  (was {row['legacy_role']})")
        for m in row["memberships"]:
            print(f"  + {m['role_id']} at {m['scope_type']} {m['scope_id']} ({m['explicit_permissions']} explicit permissions)")
        for label, key in (("keeps", "kept"), ("gains", "added"), ("loses", "removed")):
            for item in row[key]:
                print(f"    {label}: {item}")


def main(argv=None, cfg=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm", metavar="DATABASE", help="the database name, typed exactly")
    parser.add_argument("--backup-dir", metavar="DIR")
    parser.add_argument("--super-user", action="append", default=[], metavar="EMAIL", help="repeat for each Super User")
    parser.add_argument("--grant-content", action="append", default=[], metavar="EMAIL",
                        help="also give this --super-user explicit organization-wide content permissions")
    args = parser.parse_args(argv)
    cfg = cfg or settings()
    uri, name = cfg.mongodb_uri.get_secret_value(), cfg.mongodb_database
    try:
        ensure_local(uri)
        ensure_name(name)
        host = ", ".join(f"{h}:{p}" for h, p in parse_uri(uri)["nodelist"])
        print(f"Database: {name} on {host}")
        if args.apply:
            if args.confirm != name:
                raise Refused(f"Confirm the database by passing --confirm {name}.")
            if not args.backup_dir:
                raise Refused("--apply requires --backup-dir: a verified backup is written first.")
            if not args.super_user:
                raise Refused("Name at least one --super-user; the mapping never promotes anyone implicitly.")
            lock = lock_for(name)
            try:
                with MongoClient(uri, tz_aware=True, serverSelectionTimeoutMS=3500) as client:
                    target = backup(client[name], args.backup_dir)
                print(f"Verified backup written to {target}")
                report, integrity = asyncio.run(run(uri, name, cfg, args.super_user, False, args.grant_content))
            finally:
                lock.release()
            show(report)
            print("Integrity:", "ok" if integrity["ok"] else integrity["findings"])
            return 0 if integrity["ok"] else 1
        report, _ = asyncio.run(run(uri, name, cfg, args.super_user, True, args.grant_content))
        show(report)
        print("\nDry run. Nothing was changed.")
        return 0
    except (Refused, Problem) as exc:
        print(f"Refused: {getattr(exc, 'message', exc)}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
