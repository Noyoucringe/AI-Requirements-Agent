"""Operator-only workspace reset, backup and restore. Dry run unless told otherwise.

    python -m backend.reset_workspace                                  dry run: show what would change
    python -m backend.reset_workspace --backup-dir D:\\studio-backups   verified backup only
    python -m backend.reset_workspace --new-database NAME --confirm CURRENT
        create NAME as an empty, initialized workspace with the same organization, accounts,
        provider preferences and requirement counter; CURRENT is left untouched for rollback
    python -m backend.reset_workspace --apply --confirm CURRENT --backup-dir DIR
        back up CURRENT, verify the backup, then clear its workspace data in place
    python -m backend.reset_workspace --restore DIR --target NAME --confirm NAME
        restore a backup into an empty database

Stop the application first: every write mode takes the same lock as the API worker. Backups
contain password hashes and requirement content; keep them outside the repository.
"""

import argparse
import asyncio
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import bson
from filelock import FileLock, Timeout
from pymongo import AsyncMongoClient, MongoClient
from pymongo.uri_parser import parse_uri

from .app import schema
from .app.config import ROOT, STATE, settings

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
SYSTEM = {"admin", "local", "config"}
# Copied into a new workspace database. Sign-in sessions are never copied.
CARRIED = ("organizations", "accounts", "preferences", "counters")


class Refused(Exception):
    pass


def ensure_local(uri):
    hosts = {host for host, _ in parse_uri(uri)["nodelist"]}
    if not hosts or not hosts <= LOOPBACK:
        raise Refused("The MongoDB URI is not a loopback address. Only local development databases can be reset.")


def ensure_name(name):
    if name in SYSTEM or not name:
        raise Refused(f"Refusing to operate on the system database {name!r}.")


def lock_for(name):
    lock = FileLock(STATE / (name + ".lock"))
    try:
        STATE.mkdir(exist_ok=True)
        lock.acquire(timeout=0)
    except Timeout:
        raise Refused(f"Requirements Studio is running against {name}. Stop it first.") from None
    return lock


def plan(db):
    names = set(db.list_collection_names())
    rows = []
    for name in sorted(names | set(schema.COLLECTIONS)):
        if name in schema.WORKSPACE_DATA:
            action = "clear"
        elif name == "auth_sessions":
            action = "clear (sign everyone out)"
        elif name in schema.PRESERVED:
            action = "keep"
        else:
            action = "not touched (outside allowlist)"
        rows.append((name, db[name].estimated_document_count() if name in names else 0, action))
    return rows


def show(db, uri_host):
    print(f"Database: {db.name} on {uri_host}")
    for name, count, action in plan(db):
        print(f"  {name:<24}{count:>10}  {action}")


def backup(db, root):
    """Write every collection as mongodump-compatible BSON and verify it by reading it back."""
    root = Path(root).resolve()
    if root == ROOT or ROOT in root.parents:
        raise Refused("Choose a backup directory outside the repository; backups contain private data.")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = root / f"{db.name}-{stamp}"
    folder = target / db.name
    folder.mkdir(parents=True)
    manifest = {"database": db.name, "created_at": stamp, "schema_version": schema.SCHEMA_VERSION, "collections": {}}
    for name in sorted(db.list_collection_names()):
        path = folder / (name + ".bson")
        digest = hashlib.sha256()
        count = 0
        with path.open("wb") as out:
            for document in db[name].find().sort("_id", 1):
                data = bson.encode(document)
                out.write(data)
                digest.update(data)
                count += 1
        manifest["collections"][name] = {"documents": count, "sha256": digest.hexdigest()}
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    verify(target, db)
    return target


def read(path):
    data = path.read_bytes()
    return data, bson.decode_all(data)


def verify(target, db=None):
    manifest = json.loads((Path(target) / "manifest.json").read_text(encoding="utf-8"))
    folder = Path(target) / manifest["database"]
    for name, info in manifest["collections"].items():
        data, documents = read(folder / (name + ".bson"))
        if len(documents) != info["documents"] or hashlib.sha256(data).hexdigest() != info["sha256"]:
            raise Refused(f"Backup verification failed for {name}. Nothing was changed.")
        if db is not None and db[name].count_documents({}) != info["documents"]:
            raise Refused(f"{name} changed while it was being backed up. Nothing was changed.")
    return manifest


async def initialize(uri, name, cfg):
    client = AsyncMongoClient(uri, tz_aware=True)
    try:
        from .app.catalog import migrate

        await schema.initialize(client[name], cfg, migrate)
    finally:
        await client.close()


def clear(db):
    for name in (*schema.WORKSPACE_DATA, "auth_sessions"):
        db[name].delete_many({})
    # Access to the projects just cleared must not linger. Organization and portfolio access, the
    # audit trail and the organization structure are kept.
    now = datetime.now(UTC)
    db.memberships.update_many(
        {"scope_type": "project", "current": True},
        {"$set": {"status": "removed", "current": False, "removed_at": now, "updated_at": now}},
    )
    # Legacy migration markers describe data that no longer exists.
    db.schema_metadata.update_one({"_id": "schema"}, {"$set": {"migrations": [], "reset_at": datetime.now(UTC)}})


def new_database(client, source, name, reset_counter):
    ensure_name(name)
    target = client[name]
    if name == source.name:
        raise Refused("The new database must have a different name.")
    if any(target[c].estimated_document_count() for c in target.list_collection_names()):
        raise Refused(f"{name} already contains data. Choose an unused name.")
    for collection in CARRIED:
        if collection == "counters" and reset_counter:
            continue
        documents = list(source[collection].find())
        if documents:
            target[collection].insert_many(documents)


def restore(client, folder, name):
    manifest = verify(folder)
    target = client[name]
    if any(target[c].estimated_document_count() for c in target.list_collection_names()):
        raise Refused(f"{name} is not empty. Restore only into an empty database.")
    source = Path(folder) / manifest["database"]
    for collection in manifest["collections"]:
        _, documents = read(source / (collection + ".bson"))
        if documents:
            target[collection].insert_many(documents, bypass_document_validation=True)
    return manifest


def main(argv=None, cfg=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument("--apply", action="store_true", help="clear workspace data in the configured database")
    parser.add_argument("--new-database", metavar="NAME", help="create a fresh workspace database instead")
    parser.add_argument("--restore", metavar="DIR", help="restore a backup directory")
    parser.add_argument("--target", metavar="NAME", help="database to restore into")
    parser.add_argument("--confirm", metavar="NAME", help="the database name, typed exactly")
    parser.add_argument("--backup-dir", metavar="DIR", help="where to write a verified backup")
    parser.add_argument("--reset-counter", action="store_true", help="with --new-database only: restart requirement IDs")
    args = parser.parse_args(argv)
    cfg = cfg or settings()
    uri = cfg.mongodb_uri.get_secret_value()
    name = cfg.mongodb_database
    try:
        ensure_local(uri)
        ensure_name(name)
        host = ", ".join(f"{h}:{p}" for h, p in parse_uri(uri)["nodelist"])
        if args.reset_counter and not args.new_database:
            raise Refused("--reset-counter is only allowed with --new-database: reused IDs would collide with history.")
        with MongoClient(uri, tz_aware=True, serverSelectionTimeoutMS=3500) as client:
            client.admin.command("ping")
            if args.restore:
                if not args.target or args.confirm != args.target:
                    raise Refused("Give --target NAME and repeat it with --confirm NAME.")
                ensure_name(args.target)
                lock = lock_for(args.target)
                try:
                    manifest = restore(client, args.restore, args.target)
                finally:
                    lock.release()
                print(f"Restored {manifest['database']} backup into {args.target}.")
                return 0
            db = client[name]
            show(db, host)
            if not (args.apply or args.new_database or args.backup_dir):
                print("\nDry run. Nothing was changed.")
                return 0
            if (args.apply or args.new_database) and args.confirm != name:
                raise Refused(f"Confirm the current database by passing --confirm {name}.")
            if args.apply and not args.backup_dir:
                raise Refused("--apply requires --backup-dir; data is cleared only after a verified backup.")
            lock = lock_for(name)
            try:
                if args.backup_dir:
                    target = backup(db, args.backup_dir)
                    print(f"\nVerified backup written to {target}")
                if args.new_database:
                    new_database(client, db, args.new_database, args.reset_counter)
                    asyncio.run(initialize(uri, args.new_database, cfg))
                    print(f"\nCreated empty workspace database {args.new_database}. {name} was not changed.")
                    print(f"Set MONGODB_DATABASE={args.new_database} in .env and restart the backend.")
                elif args.apply:
                    clear(db)
                    asyncio.run(initialize(uri, name, cfg))
                    print(f"\nCleared workspace data in {name}. Accounts, organization, preferences and the requirement counter were kept.")
            finally:
                lock.release()
    except Refused as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
