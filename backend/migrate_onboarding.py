"""Operator-only transition of an already role-migrated workspace to exclusive, administrator-assigned roles.

    python -m backend.migrate_onboarding --super-user you@company.com
        read-only preview: schema version, counts, each account's access state and the exact changes
    python -m backend.migrate_onboarding --apply --confirm DATABASE --backup-dir DIR --super-user you@company.com
        write a verified backup, then apply the changes below (additive and idempotent)

What applying does, and nothing else:
  * brings the schema to the current version: the notifications collection and its unique indexes
  * for each --super-user, retires every other current membership (status "removed", current false,
    with a reason). The row stays, so history, authorship and ownership references still resolve.
    A project the account owns is never transferred or deleted; it is reported as needing an
    operational Business Analyst, assigned by the Super User from the application.
  * records the one approved role of every account that holds exactly one
  * writes one audit event per change

It never deletes a document, never resets the database, never creates an account and never
promotes anyone: the designated account must already be an active Organization Super User.
Stop the application first: applying takes the same lock as the API worker.
"""

import argparse
import asyncio
import sys
from datetime import UTC, datetime

from pymongo import AsyncMongoClient, MongoClient
from pymongo.uri_parser import parse_uri

from .app import schema
from .app.catalog import migrate as migrate_context
from .app.config import settings
from .app.models import Problem
from .app.rbac import audit, migration, resolve
from .app.rbac import permissions as p
from .app.rbac.onboarding import access_state
from .app.rbac.principal import Principal
from .reset_workspace import Refused, backup, ensure_local, ensure_name, lock_for

RETIRED = "Retired for the exclusive-role rule: an Organization Super User does not also operate as another role."


async def counts(db):
    names = sorted(await db.list_collection_names())
    return {name: await db[name].count_documents({}) for name in names}


async def survey(db, organization_id, designated):
    """Everything needed to decide, read-only."""
    accounts = await db.accounts.find({}).to_list()
    by_id = {a.get("account_id"): a for a in accounts}
    rows = await db.memberships.find({"organization_id": organization_id, "current": True}).to_list()
    report = {"retire": [], "needs_operational_ba": [], "primary_role_changes": [], "multi_role": [], "accounts": []}
    missing = sorted(designated - {a["_id"] for a in accounts})
    if missing:
        raise Problem("Designated Super User account does not exist: " + ", ".join(missing), 422)
    for email in sorted(designated):
        account = next(a for a in accounts if a["_id"] == email)
        mine = [m for m in rows if m["account_id"] == account["account_id"]]
        held = [m for m in mine if m["role_id"] == p.SUPER_USER and m["status"] == "active"]
        if not held:
            raise Problem(f"{email} is not an active Organization Super User. This tool never promotes anyone.", 409)
        if (account.get("status") or "active") != "active":
            raise Problem(f"{email} is not an active account.", 409)
        for m in mine:
            if m["role_id"] != p.SUPER_USER:
                report["retire"].append(
                    {"email": email, "membership_id": m["membership_id"], "role_id": m["role_id"],
                     "scope_type": m["scope_type"], "scope_id": m["scope_id"], "status": m["status"]}
                )
    retiring = {r["membership_id"] for r in report["retire"]}
    async for project in db.projects.find({"organization_id": organization_id}):
        operational = [
            m for m in rows
            if m["status"] == "active" and m["membership_id"] not in retiring and m["role_id"] != p.SUPER_USER
            and (m["scope_type"] == p.PROJECT and m["scope_id"] == project["project_id"]
                 or m["scope_type"] != p.PROJECT and m["scope_type"] != p.ORGANIZATION and m["scope_id"] == project.get("portfolio_id"))
        ]
        owner = by_id.get(project.get("owner_account_id"))
        if owner and owner["_id"] in designated and not [m for m in operational if m["role_id"] == p.BUSINESS_ANALYST]:
            report["needs_operational_ba"].append(
                {"project_id": project["project_id"], "name": project.get("name"), "owner": owner["_id"]}
            )
    for account in accounts:
        roles = {m["role_id"] for m in rows if m["account_id"] == account.get("account_id") and m["membership_id"] not in retiring}
        if account["_id"] in designated:
            roles = {p.SUPER_USER}
        if len(roles) > 1:
            report["multi_role"].append({"email": account["_id"], "roles": sorted(roles)})
        elif len(roles) == 1 and not account.get("primary_role"):
            report["primary_role_changes"].append({"email": account["_id"], "primary_role": next(iter(roles))})
        report["accounts"].append(
            {"email": account["_id"], "name": account.get("name"), "primary_role": account.get("primary_role"),
             "roles_after": sorted(roles), "status": account.get("status") or "active"}
        )
    return report


async def run(uri, name, cfg, designated, apply):
    client = AsyncMongoClient(uri, tz_aware=True)
    try:
        db = client[name]
        org = await db.organizations.find_one({"status": "active"}, sort=[("created_at", 1)])
        if not org:
            raise Refused("The workspace has not been initialized. Start the application once first.")
        organization_id = org["organization_id"]
        version = await db.schema_metadata.find_one({"_id": "schema"}) or await db.schema_metadata.find_one({})
        before = await counts(db)
        report = await survey(db, organization_id, designated)
        report["schema"] = {"recorded": (version or {}).get("version"), "target": schema.SCHEMA_VERSION}
        report["counts_before"] = before
        if not apply:
            return report
        await schema.initialize(db, cfg, migrate_context)
        await migration.seed_roles(db)
        who = Principal.system(organization_id, "onboarding-migration")
        stamp = datetime.now(UTC)
        for item in report["retire"]:
            row = await db.memberships.find_one({"membership_id": item["membership_id"]})
            if not row or not row.get("current"):
                continue  # already retired: idempotent
            result = await db.memberships.find_one_and_update(
                {"membership_id": row["membership_id"], "current": True},
                {"$set": {"status": "removed", "current": False, "removed_at": stamp, "updated_at": stamp,
                          "removed_by": "migration", "removal_reason": RETIRED}},
            )
            if result is None:
                continue
            await db.accounts.update_one({"account_id": row["account_id"]}, {"$inc": {"authorization_version": 1}})
            await audit.record(
                db, who, "access.retire_for_exclusive_role", resource_type="membership", resource_id=row["membership_id"],
                before=row, after={"status": "removed", "current": False}, detail=RETIRED,
            )
        for email in designated:
            await db.accounts.update_one(
                {"_id": email, "$or": [{"primary_role": None}, {"primary_role": {"$exists": False}}]},
                {"$set": {"primary_role": p.SUPER_USER}},
            )
        await migration.backfill_primary_roles(db, organization_id)
        report["counts_after"] = await counts(db)
        report["changed_collections"] = {
            k: [before.get(k), report["counts_after"].get(k)]
            for k in sorted(set(before) | set(report["counts_after"]))
            if before.get(k) != report["counts_after"].get(k)
        }
        report["states_after"] = {}
        for account in await db.accounts.find({}).to_list():
            who_is = await resolve(db, account, organization_id)
            state = await access_state(db, organization_id, account, who_is)
            report["states_after"][account["_id"]] = state if isinstance(state, str) else state.get("state", state)
        return report
    finally:
        await client.close()


def show(report):
    print(f"Schema: recorded {report['schema']['recorded']}, current {report['schema']['target']}")
    print("Documents per collection:", report["counts_before"])
    for a in report["accounts"]:
        print(f"  {a['email']}: primary role {a['primary_role']} -> roles after {a['roles_after']} ({a['status']})")
    for r in report["retire"]:
        print(f"  RETIRE {r['role_id']} at {r['scope_type']} {r['scope_id']} for {r['email']} (membership {r['membership_id']}, status {r['status']})")
    for r in report["primary_role_changes"]:
        print(f"  RECORD primary role {r['primary_role']} for {r['email']}")
    for r in report["multi_role"]:
        print(f"  UNRESOLVED: {r['email']} holds {r['roles']}; it stays blocked until an administrator resolves it")
    for r in report["needs_operational_ba"]:
        print(f"  NEEDS OPERATIONAL BUSINESS ANALYST: project {r['name']} ({r['project_id']}), owned by {r['owner']}; ownership is not transferred")
    if "counts_after" in report:
        print("Counts changed:", report["changed_collections"] or "none")
        print("Access states after:", report["states_after"])


def main(argv=None, cfg=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--confirm", metavar="DATABASE", help="the database name, typed exactly")
    parser.add_argument("--backup-dir", metavar="DIR")
    parser.add_argument("--super-user", action="append", default=[], metavar="EMAIL", required=True)
    args = parser.parse_args(argv)
    cfg = cfg or settings()
    uri, name = cfg.mongodb_uri.get_secret_value(), cfg.mongodb_database
    designated = {e.strip().lower() for e in args.super_user if e.strip()}
    try:
        ensure_local(uri)
        ensure_name(name)
        host = ", ".join(f"{h}:{pt}" for h, pt in parse_uri(uri)["nodelist"])
        print(f"Database: {name} on {host}")
        if not args.apply:
            show(asyncio.run(run(uri, name, cfg, designated, False)))
            print("\nPreview only. Nothing was changed.")
            return 0
        if args.confirm != name:
            raise Refused(f"Confirm the database by passing --confirm {name}.")
        if not args.backup_dir:
            raise Refused("--apply requires --backup-dir: a verified backup is written first.")
        lock = lock_for(name)
        try:
            with MongoClient(uri, tz_aware=True, serverSelectionTimeoutMS=3500) as client:
                target = backup(client[name], args.backup_dir)
            print(f"Verified backup written to {target}")
            report = asyncio.run(run(uri, name, cfg, designated, True))
        finally:
            lock.release()
        show(report)
        return 0
    except (Refused, Problem) as exc:
        print(f"Refused: {getattr(exc, 'message', exc)}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
